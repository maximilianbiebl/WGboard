(() => {
  const toast = document.querySelector("#toast");
  const offlineEnabledKey = "wgboard:offline-enabled";
  const outboxKey = "wgboard:outbox";
  const offlineListKinds = new Set(["shopping", "todo"]);
  let toastTimer;
  let syncing = false;
  let storageWarningShown = false;

  function notify(message) {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("visible"), 3200);
  }

  function csrfToken() {
    return document.cookie.split("; ").find((cookie) => cookie.startsWith("csrftoken="))?.split("=")[1] || "";
  }

  function setSyncStatus(message, offline = !navigator.onLine) {
    const status = document.querySelector("#sync-status");
    if (!status) return;
    status.textContent = message;
    status.classList.toggle("offline", offline);
  }

  function readStored(key, fallback) {
    try {
      const value = localStorage.getItem(key);
      return value ? JSON.parse(value) : fallback;
    } catch {
      notify("Lokale Offline-Daten konnten nicht gelesen werden.");
      return fallback;
    }
  }

  function writeStored(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
      return true;
    } catch {
      notify("Lokale Speicherung fehlgeschlagen. Prüfe den verfügbaren Gerätespeicher.");
      return false;
    }
  }

  function offlineEnabled() {
    try {
      return localStorage.getItem(offlineEnabledKey) === "yes";
    } catch {
      if (!storageWarningShown) notify("Offline-Speicherung ist in diesem Browser nicht verfügbar.");
      storageWarningShown = true;
      return false;
    }
  }

  function markOfflineEnabled() {
    try {
      localStorage.setItem(offlineEnabledKey, "yes");
    } catch {
      if (!storageWarningShown) notify("Offline-Speicherung ist in diesem Browser nicht verfügbar.");
      storageWarningShown = true;
    }
  }

  function clearOfflineData() {
    try {
      localStorage.removeItem(offlineEnabledKey);
      localStorage.removeItem(outboxKey);
      for (const kind of ["shopping", "todo", "movie", "bucket"]) {
        localStorage.removeItem(`wgboard:list:${kind}`);
      }
      return true;
    } catch {
      notify("Lokale Daten konnten nicht gelöscht werden.");
      return false;
    }
  }

  function cachedItems(kind) {
    const key = `wgboard:list:${kind}`;
    const items = readStored(key, []);
    if (!Array.isArray(items)) return [];
    const sharedItems = items.filter((item) => item && item.scope === "shared");
    if (sharedItems.length !== items.length) writeStored(key, sharedItems);
    return sharedItems;
  }

  function saveCachedItems(kind, items) {
    writeStored(`wgboard:list:${kind}`, items.filter((item) => item.scope === "shared"));
  }

  function outbox() {
    const operations = readStored(outboxKey, []);
    return Array.isArray(operations) ? operations : [];
  }

  function saveOutbox(operations) {
    return writeStored(outboxKey, operations);
  }

  function newId() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    return [...bytes]
      .map((byte, index) => `${[4, 6, 8, 10].includes(index) ? "-" : ""}${byte.toString(16).padStart(2, "0")}`)
      .join("");
  }

  async function request(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": decodeURIComponent(csrfToken()),
        ...options.headers,
      },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "Die Anfrage ist fehlgeschlagen.");
      error.status = response.status;
      error.data = data;
      if (response.status === 401) window.location.assign("/login/");
      throw error;
    }
    return data;
  }

  function operationForItem(operations, item) {
    return operations.find((operation) => operation.type !== "create" && operation.item_id === item.id);
  }

  function listScope(kind) {
    return document.querySelector(`[data-items="${kind}"]`)?.dataset.scope || "all";
  }

  function removeOperation(operationId) {
    saveOutbox(outbox().filter((operation) => operation.id !== operationId));
  }

  async function loadItems(kind, scope = listScope(kind)) {
    try {
      const scopeQuery = scope === "all" ? "" : `&scope=${encodeURIComponent(scope)}`;
      const result = await request(`/api/items/?kind=${encodeURIComponent(kind)}${scopeQuery}`);
      if (offlineListKinds.has(kind) && scope !== "personal") {
        markOfflineEnabled();
        saveCachedItems(kind, result.items);
      }
      renderItems(kind, result.items, scope);
      setSyncStatus(outbox().length ? "Synchronisierung ausstehend" : "Synchronisiert", false);
    } catch (error) {
      if (!error.status) {
        const supportedOfflineList = offlineListKinds.has(kind);
        const allowed = supportedOfflineList && scope !== "personal" && offlineEnabled();
        const cached = allowed ? cachedItems(kind) : [];
        renderItems(kind, cached, scope);
        setSyncStatus(
          !allowed
            ? "Diese Liste ist nur online verfügbar"
            : navigator.onLine ? "Server nicht erreichbar" : "Offline — lokale Liste",
          true,
        );
        if (!allowed) {
          notify(scope === "personal"
            ? "Persönliche Listen sind nur online verfügbar."
            : supportedOfflineList
              ? "Melde dich online an, bevor du diese Liste offline verwendest."
              : "Film- und Bucket-Listen sind derzeit nur online verfügbar.");
        }
        return;
      }
      notify(error.message);
    }
  }

  function addSyncControls(row, operation) {
    const controls = document.createElement("div");
    controls.className = "sync-conflict";
    const message = document.createElement("span");
    message.textContent = operation.conflict
      ? "Gleichzeitig geändert — welche Version soll bleiben?"
      : operation.error || "Änderung wartet auf Synchronisierung.";
    controls.append(message);
    if (operation.conflict) {
      const keepServer = document.createElement("button");
      keepServer.type = "button";
      keepServer.textContent = "Serverstand";
      keepServer.addEventListener("click", async () => {
        removeOperation(operation.id);
        await loadItems(operation.kind);
      });
      const keepMine = document.createElement("button");
      keepMine.type = "button";
      keepMine.textContent = "Meine Änderung";
      keepMine.addEventListener("click", async () => {
        const operations = outbox();
        const current = operations.find((entry) => entry.id === operation.id);
        if (!current) return;
        current.expected_version = current.conflict.version;
        delete current.conflict;
        delete current.error;
        saveOutbox(operations);
        await syncOutbox();
      });
      controls.append(keepServer, keepMine);
    } else if (operation.error) {
      const discard = document.createElement("button");
      discard.type = "button";
      discard.textContent = "Verwerfen";
      discard.addEventListener("click", async () => {
        removeOperation(operation.id);
        await loadItems(operation.kind);
      });
      controls.append(discard);
    }
    row.append(controls);
  }

  function createItemRow(item, kind, operation) {
    const row = document.createElement("li");
    row.className = `item-row${item.completed ? " completed" : ""}${operation ? " sync-pending" : ""}`;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "item-check";
    toggle.setAttribute("aria-label", item.completed ? "Als offen markieren" : "Als erledigt markieren");
    toggle.setAttribute("aria-pressed", String(item.completed));
    toggle.disabled = !item.id || (item.is_suggestion && !item.approved) ||
      Boolean(operation?.conflict || operation?.error || operation?.type === "approve");
    toggle.textContent = item.completed ? "✓" : "";
    toggle.addEventListener("click", async () => {
      try {
        await request(`/api/items/${item.id}/`, {
          method: "PATCH",
          body: JSON.stringify({ expected_version: item.version, completed: !item.completed }),
        });
        await loadItems(kind);
      } catch (error) {
        if (!error.status && item.scope === "shared" && offlineListKinds.has(kind) && offlineEnabled()) {
          const operations = outbox();
          const existing = operationForItem(operations, item);
          if (existing) {
            existing.completed = !item.completed;
          } else {
            operations.push({
              id: newId(),
              type: "toggle",
              kind,
              scope: item.scope,
              item_id: item.id,
              cached_item: item,
              completed: !item.completed,
              expected_version: item.version,
            });
          }
          if (!saveOutbox(operations)) return;
          const cached = cachedItems(kind).map((cachedItem) =>
            cachedItem.id === item.id ? { ...cachedItem, completed: !item.completed } : cachedItem,
          );
          saveCachedItems(kind, cached);
          renderItems(kind, cached);
          setSyncStatus("Offline-Änderung vorgemerkt");
          return;
        }
        notify(!error.status
          ? item.scope === "personal"
            ? "Persönliche Listen sind nur online verfügbar."
            : offlineListKinds.has(kind)
              ? "Melde dich online an, bevor du diese Liste offline verwendest."
              : "Offline-Änderungen sind nur für Einkauf und To-do verfügbar."
          : error.message);
        if (error.status) await loadItems(kind);
      }
    });

    const title = document.createElement("span");
    title.className = "item-title";
    title.textContent = item.title;
    row.append(toggle, title);

    if (!item.id) {
      const pendingLabel = document.createElement("small");
      pendingLabel.className = "sync-label";
      pendingLabel.textContent = "Wartet auf Verbindung";
      row.append(pendingLabel);
    } else if (operation && !operation.conflict && !operation.error) {
      const pendingLabel = document.createElement("small");
      pendingLabel.className = "sync-label";
      pendingLabel.textContent = "Synchronisierung ausstehend";
      row.append(pendingLabel);
    }
    if (item.id && item.is_suggestion && !item.approved) {
      const approve = document.createElement("button");
      approve.type = "button";
      approve.className = "approve";
      approve.textContent = "Freigeben";
      approve.disabled = Boolean(operation);
      approve.addEventListener("click", async () => {
        try {
          await request(`/api/items/${item.id}/`, {
            method: "PATCH",
            body: JSON.stringify({ expected_version: item.version, approved: true }),
          });
          await loadItems(kind);
        } catch (error) {
          if (!error.status && item.scope === "shared" && offlineListKinds.has(kind) && offlineEnabled()) {
            const operations = outbox();
            operations.push({
              id: newId(),
              type: "approve",
              kind,
              scope: item.scope,
              item_id: item.id,
              cached_item: item,
              approved: true,
              expected_version: item.version,
            });
            if (!saveOutbox(operations)) return;
            renderItems(kind, cachedItems(kind));
            setSyncStatus("Offline-Änderung vorgemerkt");
            return;
          }
          notify(!error.status
            ? item.scope === "personal"
              ? "Persönliche Listen sind nur online verfügbar."
              : offlineListKinds.has(kind)
                ? "Melde dich online an, bevor du diese Liste offline verwendest."
                : "Offline-Änderungen sind nur für Einkauf und To-do verfügbar."
            : error.message);
        }
      });
      row.append(approve);
    }
    if (operation?.conflict || operation?.error) addSyncControls(row, operation);
    return row;
  }

  function renderItems(kind, items, scope = listScope(kind)) {
    const list = document.querySelector(`[data-items="${kind}"]`);
    if (!list) return;
    const operations = outbox().filter((operation) =>
      operation.kind === kind &&
      (scope === "all" ? (operation.scope || "shared") === "shared" : (operation.scope || "shared") === scope),
    );
    const visibleItems = items.map((item) => {
      const operation = operationForItem(operations, item);
      if (operation?.type === "toggle") return { ...item, completed: operation.completed };
      if (operation?.type === "approve") return { ...item, approved: operation.approved };
      return item;
    });
    for (const operation of operations) {
      if (operation.type === "create" && !visibleItems.some((item) => item.client_id === operation.client_id)) {
        visibleItems.push({
          id: null,
          client_id: operation.client_id,
          kind,
          title: operation.title,
          scope: "shared",
          is_suggestion: Boolean(operation.is_suggestion),
          approved: !operation.is_suggestion,
          completed: false,
          version: 0,
        });
      } else if (operation.type !== "create" && operation.cached_item &&
        !visibleItems.some((item) => item.id === operation.item_id)) {
        visibleItems.push({
          ...operation.cached_item,
          ...(operation.type === "toggle" ? { completed: operation.completed } : { approved: operation.approved }),
        });
      }
    }

    const visible = visibleItems.filter((item) => !item.is_suggestion || item.approved || kind === "shopping");
    const rows = visible.map((item) => {
      const operation = item.id
        ? operationForItem(operations, item)
        : operations.find((entry) => entry.client_id === item.client_id);
      const row = createItemRow(item, kind, operation);
      if (operation?.conflict) {
        const serverValue = document.createElement("span");
        serverValue.className = "sync-server-value";
        serverValue.textContent = `Serverstand: ${operation.conflict.title || operation.conflict.completed}`;
        row.append(serverValue);
      }
      return row;
    });
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.className = "empty-copy";
      empty.textContent = "Noch keine Einträge.";
      rows.push(empty);
    }
    list.replaceChildren(...rows);
    const count = document.querySelector(`[data-count="${kind}"]`);
    if (count) count.textContent = String(visibleItems.filter((item) => !item.completed).length);
  }

  async function refreshAfterSync(kind) {
    const scope = listScope(kind);
    if (scope !== "personal") return loadItems(kind, scope);
    try {
      const result = await request(`/api/items/?kind=${encodeURIComponent(kind)}&scope=shared`);
      saveCachedItems(kind, result.items);
    } catch (error) {
      if (error.status) notify(error.message);
    }
  }

  async function syncOutbox() {
    if (syncing || !navigator.onLine || !offlineEnabled()) return;
    syncing = true;
    const changedKinds = new Set();
    try {
      for (const pending of outbox()) {
        if (pending.conflict || pending.error) continue;
        try {
          if (pending.type === "create") {
            await request("/api/items/", {
              method: "POST",
              body: JSON.stringify({
                kind: pending.kind,
                title: pending.title,
                scope: pending.scope || "shared",
                is_suggestion: Boolean(pending.is_suggestion),
                client_id: pending.client_id,
              }),
            });
          } else {
            await request(`/api/items/${pending.item_id}/`, {
              method: "PATCH",
              body: JSON.stringify({
                expected_version: pending.expected_version,
                [pending.type === "toggle" ? "completed" : "approved"]: pending.type === "toggle"
                  ? pending.completed
                  : pending.approved,
              }),
            });
          }
          removeOperation(pending.id);
          changedKinds.add(pending.kind);
        } catch (error) {
          const operations = outbox();
          const current = operations.find((operation) => operation.id === pending.id);
          if (!current) continue;
          if (error.status === 409 && error.data?.item) {
            const desiredField = current.type === "toggle" ? "completed" : "approved";
            const desiredValue = current.type === "toggle" ? current.completed : current.approved;
            if (current.type !== "create" && error.data.item[desiredField] === desiredValue) {
              removeOperation(current.id);
              changedKinds.add(current.kind);
              continue;
            }
            current.conflict = error.data.item;
            changedKinds.add(current.kind);
            if (!saveOutbox(operations)) break;
            continue;
          }
          if (!error.status) break;
          current.error = error.message;
          changedKinds.add(current.kind);
          if (!saveOutbox(operations)) break;
        }
      }
      for (const kind of changedKinds) await refreshAfterSync(kind);
      setSyncStatus(outbox().length ? "Synchronisierung benötigt Aufmerksamkeit" : "Synchronisiert", false);
    } finally {
      syncing = false;
    }
  }

  function configureOfflineShell() {
    const shell = document.querySelector("[data-offline-shell]");
    if (!shell) return;
    const path = window.location.pathname.replace(/\/+$/, "");
    let kind = null;
    if (path === "/dashboard" || path === "/offline") kind = "shopping";
    if (path === "/lists/shopping" || path === "/lists/todo") kind = path.split("/")[2];
    if (!kind) {
      shell.querySelector("[data-offline-title]").textContent = "Diese Liste ist offline nicht verfügbar";
      shell.querySelector(".list-intro").textContent =
        "Film- und Bucket-Listen benötigen eine Verbindung. Einkauf und To-do kannst du hier weiterhin offline öffnen.";
      const form = shell.querySelector("form[data-add-form]");
      form.hidden = true;
      form.removeAttribute("data-add-form");
      const list = shell.querySelector("ul[data-items]");
      const message = document.createElement("li");
      message.className = "empty-copy";
      message.textContent = "Öffne eine offline verfügbare Liste.";
      list.replaceChildren(message);
      list.removeAttribute("data-items");
      shell.querySelector("[data-list]").removeAttribute("data-list");
      shell.querySelector("[data-count]").removeAttribute("data-count");
      return;
    }
    shell.querySelectorAll("[data-items], [data-add-form], [data-list], [data-count]").forEach((element) => {
      if (element.hasAttribute("data-items")) element.dataset.items = kind;
      if (element.hasAttribute("data-add-form")) element.dataset.addForm = kind;
      if (element.hasAttribute("data-list")) element.dataset.list = kind;
      if (element.hasAttribute("data-count")) element.dataset.count = kind;
    });
    shell.querySelector("[data-offline-title]").textContent = kind === "todo" ? "To-do-Liste" : "Einkaufsliste";
    shell.querySelector("#offline-input").placeholder = kind === "todo" ? "Neue Aufgabe..." : "Was brauchen wir?";
    const suggestionField = shell.querySelector("[data-suggestion-field]");
    if (suggestionField) suggestionField.hidden = kind !== "shopping";
    shell.querySelector("[data-offline-shopping]").classList.toggle("active", kind === "shopping");
    shell.querySelector("[data-offline-todo]").classList.toggle("active", kind === "todo");
  }

  configureOfflineShell();

  document.querySelectorAll("[data-add-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const kind = form.dataset.addForm;
      const scope = form.dataset.listScope || "shared";
      const input = form.elements.title;
      const title = input.value.trim();
      const isSuggestion = kind === "shopping" && Boolean(form.elements.is_suggestion?.checked);
      if (!title) return;
      if (!navigator.onLine && (scope !== "shared" || !offlineListKinds.has(kind) || !offlineEnabled())) {
        notify(scope === "personal"
          ? "Persönliche Listen sind nur online verfügbar."
          : offlineListKinds.has(kind)
            ? "Melde dich online an, bevor du offline Einträge speicherst."
            : "Film- und Bucket-Listen sind derzeit nur online verfügbar.");
        return;
      }

      const clientId = newId();
      try {
        if (!navigator.onLine) throw new TypeError("offline");
        await request("/api/items/", {
          method: "POST",
          body: JSON.stringify({ kind, title, scope, is_suggestion: isSuggestion, client_id: clientId }),
        });
        input.value = "";
        if (form.elements.is_suggestion) form.elements.is_suggestion.checked = false;
        await loadItems(kind);
      } catch (error) {
        if (!error.status && scope === "shared" && offlineListKinds.has(kind) && offlineEnabled()) {
          const operations = outbox();
          operations.push({ id: newId(), type: "create", client_id: clientId, kind, scope, title, is_suggestion: isSuggestion });
          if (!saveOutbox(operations)) return;
          input.value = "";
          if (form.elements.is_suggestion) form.elements.is_suggestion.checked = false;
          renderItems(kind, cachedItems(kind), scope);
          setSyncStatus("Offline-Änderung vorgemerkt");
        } else {
          notify(!error.status
            ? scope === "personal"
              ? "Persönliche Listen sind nur online verfügbar."
              : "Diese Liste kann derzeit nur online geändert werden."
            : error.message);
        }
      }
    });
  });

  async function loadEvents() {
    const list = document.querySelector("#event-list");
    if (!list) return;
    try {
      const selectedDate = document.querySelector("#calendar-strip")?.dataset.selectedDate;
      const dateQuery = selectedDate ? `?date=${encodeURIComponent(selectedDate)}` : "";
      const result = await request(`/api/events/${dateQuery}`);
      if (!result.events.length) {
        list.replaceChildren(Object.assign(document.createElement("p"), {
          className: "empty-copy",
          textContent: "An diesem Tag sind noch keine Termine eingetragen.",
        }));
        return;
      }
      const rows = result.events.map((event) => {
        const row = document.createElement("div");
        row.className = "event-row";
        const date = new Date(event.starts_at);
        const time = document.createElement("span");
        time.className = "event-time";
        time.textContent = new Intl.DateTimeFormat("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }).format(date);
        const title = document.createElement("span");
        title.textContent = event.title;
        row.append(time, title);
        return row;
      });
      list.replaceChildren(...rows);
    } catch (error) {
      if (error.status) notify(error.message);
    }
  }

  const themeToggle = document.querySelector("#theme-toggle");
  if (themeToggle) {
    const savedTheme = localStorage.getItem("wgboard-theme");
    if (savedTheme === "light" || savedTheme === "dark") document.documentElement.dataset.theme = savedTheme;
    themeToggle.addEventListener("click", () => {
      const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = theme;
      localStorage.setItem("wgboard-theme", theme);
    });
  }

  document.querySelectorAll("[data-logout-form]").forEach((form) => {
    form.addEventListener("submit", clearOfflineData);
  });

  document.querySelectorAll("[data-clear-offline]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!window.confirm("Offline-Listen und noch nicht synchronisierte Änderungen auf diesem Gerät löschen?")) return;
      if (!clearOfflineData()) return;
      document.querySelectorAll("[data-items]").forEach((list) => {
        const empty = document.createElement("li");
        empty.className = "empty-copy";
        empty.textContent = "Offline-Daten wurden gelöscht.";
        list.replaceChildren(empty);
      });
      document.querySelectorAll("[data-count]").forEach((count) => { count.textContent = "0"; });
      setSyncStatus("Lokale Daten gelöscht", true);
    });
  });

  const monthLabel = document.querySelector("#month-label");
  const calendarStrip = document.querySelector("#calendar-strip");
  if (calendarStrip && monthLabel) {
    let monthOffset = 0;
    let expanded = false;
    let selectedDate = new Date();
    const eventForm = document.querySelector("#event-form");
    const dateKey = (day) => [
      day.getFullYear(),
      String(day.getMonth() + 1).padStart(2, "0"),
      String(day.getDate()).padStart(2, "0"),
    ].join("-");
    const renderCalendar = () => {
      const now = new Date();
      const first = new Date(now.getFullYear(), now.getMonth() + monthOffset, 1);
      calendarStrip.dataset.selectedDate = dateKey(selectedDate);
      monthLabel.textContent = new Intl.DateTimeFormat("de-DE", { month: "long", year: "numeric" }).format(first);
      const selectedLabel = document.querySelector("#selected-date-label");
      if (selectedLabel) {
        selectedLabel.textContent = new Intl.DateTimeFormat("de-DE", {
          weekday: "long",
          day: "numeric",
          month: "long",
        }).format(selectedDate);
      }
      const rangeStart = expanded || monthOffset !== 0 ? first : now;
      const start = new Date(rangeStart.getFullYear(), rangeStart.getMonth(), rangeStart.getDate() - ((rangeStart.getDay() + 6) % 7));
      const days = [];
      for (let index = 0; index < (expanded ? 42 : 14); index += 1) {
        const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + index);
        const key = dateKey(day);
        const cell = document.createElement("button");
        cell.type = "button";
        cell.dataset.date = key;
        cell.className = `day-cell${day.toDateString() === now.toDateString() && monthOffset === 0 ? " today" : ""}${key === dateKey(selectedDate) ? " selected" : ""}${expanded && day.getMonth() !== first.getMonth() ? " outside" : ""}`;
        cell.setAttribute("aria-label", new Intl.DateTimeFormat("de-DE", {
          weekday: "long",
          day: "numeric",
          month: "long",
          year: "numeric",
        }).format(day));
        cell.setAttribute("aria-pressed", String(key === dateKey(selectedDate)));
        const weekday = document.createElement("span");
        weekday.textContent = new Intl.DateTimeFormat("de-DE", { weekday: "short" }).format(day);
        const number = document.createElement("strong");
        number.textContent = String(day.getDate());
        cell.append(weekday, number);
        cell.addEventListener("click", () => {
          selectedDate = day;
          renderCalendar();
          loadEvents();
        });
        days.push(cell);
      }
      calendarStrip.classList.toggle("expanded", expanded);
      calendarStrip.replaceChildren(...days);
    };
    document.querySelector("#month-prev").addEventListener("click", () => {
      monthOffset -= 1;
      selectedDate = new Date(new Date().getFullYear(), new Date().getMonth() + monthOffset, 1);
      renderCalendar();
      loadEvents();
    });
    document.querySelector("#month-next").addEventListener("click", () => {
      monthOffset += 1;
      selectedDate = new Date(new Date().getFullYear(), new Date().getMonth() + monthOffset, 1);
      renderCalendar();
      loadEvents();
    });
    const expand = document.querySelector("#calendar-expand");
    expand.addEventListener("click", () => {
      expanded = !expanded;
      expand.setAttribute("aria-expanded", String(expanded));
      expand.setAttribute("aria-label", expanded ? "Monatsansicht schließen" : "Monatsansicht öffnen");
      expand.textContent = expanded ? "⌃" : "⌄";
      renderCalendar();
    });
    eventForm?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const title = eventForm.elements.title.value.trim();
      const localDate = eventForm.elements.starts_at.value;
      if (!title || !localDate) return;
      try {
        await request("/api/events/", {
          method: "POST",
          body: JSON.stringify({ title, starts_at: new Date(localDate).toISOString() }),
        });
        eventForm.reset();
        const eventDay = new Date(localDate);
        const now = new Date();
        monthOffset = (eventDay.getFullYear() - now.getFullYear()) * 12 + eventDay.getMonth() - now.getMonth();
        selectedDate = eventDay;
        renderCalendar();
        await loadEvents();
      } catch (error) {
        notify(error.message);
      }
    });
    renderCalendar();
  }

  const todayLabel = document.querySelector("#today-label");
  if (todayLabel) todayLabel.textContent = new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long" }).format(new Date());
  const listKinds = [...new Set([...document.querySelectorAll("[data-items]")].map((list) => list.dataset.items))];
  if (listKinds.length) {
    listKinds.forEach((kind) => loadItems(kind));
    syncOutbox();
    if (document.querySelector("#event-list")) loadEvents();
    window.addEventListener("online", () => {
      setSyncStatus("Verbindung wird hergestellt...", false);
      listKinds.forEach((kind) => loadItems(kind));
      syncOutbox();
      if (document.querySelector("#event-list")) loadEvents();
    });
    window.addEventListener("offline", () => {
      setSyncStatus(
        listKinds.every((kind) => offlineListKinds.has(kind) && listScope(kind) !== "personal")
          ? "Offline — lokale Liste"
          : "Offline — Liste nicht verfügbar",
        true,
      );
      listKinds.forEach((kind) => renderItems(
        kind,
        offlineListKinds.has(kind) && listScope(kind) !== "personal" && offlineEnabled() ? cachedItems(kind) : [],
        listScope(kind),
      ));
    });
    window.setInterval(() => {
      if (!navigator.onLine) return;
      listKinds.forEach((kind) => loadItems(kind));
      syncOutbox();
      if (document.querySelector("#event-list")) loadEvents();
    }, 5000);
  }

  if ("serviceWorker" in navigator && !navigator.serviceWorker.controller && (location.protocol === "https:" || location.hostname === "localhost")) {
    navigator.serviceWorker.register("/service-worker.js").catch(() => notify("Offline-Shell konnte nicht eingerichtet werden."));
  }
})();
