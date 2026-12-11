(() => {
  const toast = document.querySelector("#toast");
  let toastTimer;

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
      if (response.status === 409) throw new Error("Dieser Eintrag wurde zwischenzeitlich geändert. Die aktuelle Version wird geladen.");
      if (response.status === 401) window.location.assign("/login/");
      throw new Error(data.error || "Die Anfrage ist fehlgeschlagen.");
    }
    return data;
  }

  function createItemRow(item, kind) {
    const row = document.createElement("li");
    row.className = `item-row${item.completed ? " completed" : ""}`;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "item-check";
    toggle.setAttribute("aria-label", item.completed ? "Als offen markieren" : "Als erledigt markieren");
    toggle.setAttribute("aria-pressed", String(item.completed));
    toggle.disabled = item.is_suggestion && !item.approved;
    toggle.textContent = item.completed ? "✓" : "";
    toggle.addEventListener("click", async () => {
      try {
        await request(`/api/items/${item.id}/`, {
          method: "PATCH",
          body: JSON.stringify({ expected_version: item.version, completed: !item.completed }),
        });
        await loadItems(kind);
      } catch (error) {
        notify(error.message);
        await loadItems(kind);
      }
    });

    const title = document.createElement("span");
    title.className = "item-title";
    title.textContent = item.title;
    row.append(toggle, title);

    if (item.is_suggestion && !item.approved) {
      const approve = document.createElement("button");
      approve.type = "button";
      approve.className = "approve";
      approve.textContent = "Freigeben";
      approve.addEventListener("click", async () => {
        try {
          await request(`/api/items/${item.id}/`, {
            method: "PATCH",
            body: JSON.stringify({ expected_version: item.version, approved: true }),
          });
          await loadItems(kind);
        } catch (error) {
          notify(error.message);
          await loadItems(kind);
        }
      });
      row.append(approve);
    }
    return row;
  }

  async function loadItems(kind) {
    try {
      const result = await request(`/api/items/?kind=${encodeURIComponent(kind)}`);
      const list = document.querySelector(`[data-items="${kind}"]`);
      const visible = result.items.filter((item) => !item.is_suggestion || item.approved || kind === "shopping");
      list.replaceChildren(...visible.map((item) => createItemRow(item, kind)));
      const remaining = result.items.filter((item) => !item.completed).length;
      document.querySelector(`[data-count="${kind}"]`).textContent = String(remaining);
    } catch (error) {
      notify(error.message);
    }
  }

  document.querySelectorAll("[data-add-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const kind = form.dataset.addForm;
      const input = form.elements.title;
      const title = input.value.trim();
      if (!title) return;
      try {
        await request("/api/items/", {
          method: "POST",
          body: JSON.stringify({ kind, title }),
        });
        input.value = "";
        await loadItems(kind);
      } catch (error) {
        notify(error.message);
      }
    });
  });

  async function loadEvents() {
    const list = document.querySelector("#event-list");
    if (!list) return;
    try {
      const result = await request("/api/events/");
      if (!result.events.length) {
        list.replaceChildren(Object.assign(document.createElement("p"), {
          className: "empty-copy",
          textContent: "Noch keine Termine eingetragen.",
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
      notify(error.message);
    }
  }

  const eventForm = document.querySelector("#event-form");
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
      await loadEvents();
    } catch (error) {
      notify(error.message);
    }
  });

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

  const monthLabel = document.querySelector("#month-label");
  const calendarStrip = document.querySelector("#calendar-strip");
  if (calendarStrip && monthLabel) {
    let monthOffset = 0;
    let expanded = false;
    const renderCalendar = () => {
      const now = new Date();
      const first = new Date(now.getFullYear(), now.getMonth() + monthOffset, 1);
      monthLabel.textContent = new Intl.DateTimeFormat("de-DE", { month: "long", year: "numeric" }).format(first);
      const rangeStart = expanded || monthOffset !== 0 ? first : now;
      const start = new Date(
        rangeStart.getFullYear(),
        rangeStart.getMonth(),
        rangeStart.getDate() - ((rangeStart.getDay() + 6) % 7),
      );
      const count = expanded ? 42 : 14;
      const days = [];
      for (let index = 0; index < count; index += 1) {
        const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + index);
        const cell = document.createElement("div");
        cell.className = `day-cell${day.toDateString() === now.toDateString() && monthOffset === 0 ? " today" : ""}${expanded && day.getMonth() !== first.getMonth() ? " outside" : ""}`;
        const weekday = document.createElement("span");
        weekday.textContent = new Intl.DateTimeFormat("de-DE", { weekday: "short" }).format(day);
        const number = document.createElement("strong");
        number.textContent = String(day.getDate());
        cell.append(weekday, number);
        days.push(cell);
      }
      calendarStrip.classList.toggle("expanded", expanded);
      calendarStrip.replaceChildren(...days);
    };
    document.querySelector("#month-prev").addEventListener("click", () => { monthOffset -= 1; renderCalendar(); });
    document.querySelector("#month-next").addEventListener("click", () => { monthOffset += 1; renderCalendar(); });
    const expand = document.querySelector("#calendar-expand");
    expand.addEventListener("click", () => {
      expanded = !expanded;
      expand.setAttribute("aria-expanded", String(expanded));
      expand.setAttribute("aria-label", expanded ? "Monatsansicht schließen" : "Monatsansicht öffnen");
      expand.textContent = expanded ? "⌃" : "⌄";
      renderCalendar();
    });
    renderCalendar();
  }

  const todayLabel = document.querySelector("#today-label");
  if (todayLabel) todayLabel.textContent = new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long" }).format(new Date());
  if (document.querySelector("[data-items]")) {
    loadItems("shopping");
    loadItems("todo");
    loadEvents();
  }
})();
