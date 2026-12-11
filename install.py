#!/usr/bin/env python3
"""Interactive, SSH-only installer for a remote Docker Compose host."""

import json
import re
import secrets
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
REMOTE_DIR = "/opt/wgboard"
ENV_KEYS = {
    "DJANGO_SECRET_KEY",
    "DJANGO_ALLOWED_HOSTS",
    "CSRF_TRUSTED_ORIGINS",
    "SECURE_SSL_REDIRECT",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "BOOTSTRAP_ADMIN_EMAIL",
    "BOOTSTRAP_ADMIN_PASSWORD",
    "DOMAIN",
    "APP_BIND_ADDRESS",
    "APP_PORT",
    "PROXY_NETWORK_NAME",
    "PROXY_NETWORK_EXTERNAL",
}
DOMAIN_RE = re.compile(
    r"(?=^.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
SAFE_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{16,}\Z")
IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z")
NETWORK_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


class InstallError(Exception):
    pass


def run(args, *, check=True, capture=False, input_text=None):
    try:
        result = subprocess.run(
            args,
            check=False,
            text=True,
            input=input_text,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
    except FileNotFoundError as error:
        raise InstallError(f"Required command not found: {args[0]}") from error
    if check and result.returncode:
        detail = (result.stderr or "").strip() if capture else ""
        raise InstallError(f"Command failed ({result.returncode}): {shlex.join(args)}{': ' + detail if detail else ''}")
    return result


def ssh(target, command, *, check=True, capture=False, input_text=None):
    return run(
        ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", target, command],
        check=check,
        capture=capture,
        input_text=input_text,
    )


def ask_choice(prompt, choices):
    print(prompt)
    for index, choice in enumerate(choices, start=1):
        print(f"  {index}. {choice}")
    while True:
        answer = input("Auswahl [1]: ").strip() or "1"
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return int(answer) - 1
        print("Bitte eine gültige Nummer eingeben.")


def docker_contexts():
    result = run(["docker", "context", "ls", "--format", "{{.Name}}"], capture=True)
    contexts = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not contexts:
        raise InstallError("Kein Docker Context gefunden. Lege zuerst einen SSH-Docker-Context an.")
    return contexts


def context_target(context):
    result = run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", context],
        capture=True,
    )
    return ssh_target(result.stdout.strip())


def ssh_target(endpoint):
    try:
        parsed = urlparse(endpoint)
        port = parsed.port
    except ValueError as error:
        raise InstallError("Der SSH-Endpunkt im Docker Context ist ungültig.") from error
    if parsed.scheme != "ssh" or not parsed.hostname:
        raise InstallError("Der ausgewählte Docker Context muss auf ssh://host zeigen.")
    if parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise InstallError("Der Docker Context darf keine Zugangsdaten oder zusätzlichen URL-Parameter enthalten.")
    if port:
        raise InstallError("Lege einen SSH-Config-Alias für benutzerdefinierte SSH-Ports an und verwende diesen im Docker Context.")
    if ":" in parsed.hostname:
        raise InstallError("Verwende für IPv6 einen SSH-Config-Alias im Docker Context.")
    if parsed.username and not re.fullmatch(r"[A-Za-z0-9_.-]+", parsed.username):
        raise InstallError("Der SSH-Benutzername enthält nicht unterstützte Zeichen.")
    target = f"{parsed.username + '@' if parsed.username else ''}{parsed.hostname}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]*", target):
        raise InstallError("Der SSH-Host im Docker Context enthält nicht unterstützte Zeichen.")
    return target


def validate_domain(value):
    domain = value.strip().lower()
    if not DOMAIN_RE.fullmatch(domain):
        raise InstallError("Bitte eine gültige Domain wie wgboard.example.com eingeben.")
    return domain


def validate_email(value):
    email = value.strip()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        raise InstallError("Bitte eine gültige E-Mail-Adresse eingeben.")
    return email


def validate_compose_version(output):
    match = re.search(r"\bv?([0-9]+)\.([0-9]+)\.([0-9]+)\b", output)
    if not match:
        raise InstallError("Die Docker-Compose-Version konnte nicht erkannt werden; benötigt wird v2.33.0 oder neuer.")
    version = tuple(map(int, match.groups()))
    if version < (2, 33, 0):
        raise InstallError(
            f"Docker Compose {match.group(0)} ist zu alt; benötigt wird v2.33.0 oder neuer."
        )
    return version


def parse_env(contents):
    result = {}
    for line in contents.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if separator and key in ENV_KEYS:
            result[key] = value
    return result


def remote_env(target):
    exists = ssh(target, f"test -f {REMOTE_DIR}/.env", check=False)
    if exists.returncode:
        return None
    return parse_env(ssh(target, f"cat {REMOTE_DIR}/.env", capture=True).stdout)


def listening_ports(target):
    result = ssh(target, "ss -H -ltn", capture=True)
    return parse_listening_ports(result.stdout)


def parse_listening_ports(output):
    ports = set()
    for line in output.splitlines():
        columns = line.split()
        if len(columns) < 4:
            continue
        match = re.search(r":([0-9]+)$", columns[3])
        if match:
            ports.add(int(match.group(1)))
    return ports


def published_ports(context):
    containers = run(["docker", "--context", context, "ps", "-q"], capture=True).stdout.split()
    ports = set()
    for container in containers:
        inspect = run(["docker", "--context", context, "inspect", container], capture=True)
        try:
            details = json.loads(inspect.stdout)[0]["NetworkSettings"]["Ports"] or {}
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            raise InstallError("Docker lieferte ungültige Port-Informationen für einen laufenden Container.") from error
        for bindings in details.values():
            for binding in bindings or []:
                try:
                    ports.add(int(binding["HostPort"]))
                except (KeyError, TypeError, ValueError) as error:
                    raise InstallError("Docker lieferte eine ungültige Host-Port-Bindung.") from error
    return ports


def make_env(old, domain, app_port, admin_email, proxy_network_name="wgboard-proxy", proxy_network_external=False):
    if old:
        for key in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD"):
            if not SAFE_SECRET_RE.fullmatch(old.get(key, "")):
                raise InstallError(f"Bestehende Konfiguration enthält keinen gültigen Wert für {key}.")
        if old.get("BOOTSTRAP_ADMIN_PASSWORD") and not SAFE_SECRET_RE.fullmatch(old["BOOTSTRAP_ADMIN_PASSWORD"]):
            raise InstallError("Die gespeicherte Bootstrap-Admin-Passphrase ist ungültig.")
        for key in ("POSTGRES_DB", "POSTGRES_USER", "BOOTSTRAP_ADMIN_EMAIL"):
            if not old.get(key):
                raise InstallError(f"Bestehende Konfiguration enthält keinen Wert für {key}.")
        for key in ("POSTGRES_DB", "POSTGRES_USER"):
            if not IDENTIFIER_RE.fullmatch(old[key]):
                raise InstallError(f"Bestehende Konfiguration enthält einen ungültigen PostgreSQL-Bezeichner in {key}.")
        if not EMAIL_RE.fullmatch(old["BOOTSTRAP_ADMIN_EMAIL"]):
            raise InstallError("Die gespeicherte Admin-E-Mail-Adresse ist ungültig.")
        bootstrap_email = old["BOOTSTRAP_ADMIN_EMAIL"]
        bootstrap_password = old.get("BOOTSTRAP_ADMIN_PASSWORD", "")
        secret_key = old["DJANGO_SECRET_KEY"]
        db_password = old["POSTGRES_PASSWORD"]
    else:
        bootstrap_email = admin_email
        bootstrap_password = secrets.token_urlsafe(32)
        secret_key = secrets.token_urlsafe(48)
        db_password = secrets.token_urlsafe(36)

    values = {
        "DJANGO_SECRET_KEY": secret_key,
        "DJANGO_ALLOWED_HOSTS": f"{domain},localhost,127.0.0.1",
        "CSRF_TRUSTED_ORIGINS": f"https://{domain}",
        "SECURE_SSL_REDIRECT": "true",
        "POSTGRES_DB": old.get("POSTGRES_DB", "wgboard") if old else "wgboard",
        "POSTGRES_USER": old.get("POSTGRES_USER", "wgboard") if old else "wgboard",
        "POSTGRES_PASSWORD": db_password,
        "BOOTSTRAP_ADMIN_EMAIL": bootstrap_email,
        "BOOTSTRAP_ADMIN_PASSWORD": bootstrap_password,
        "DOMAIN": domain,
        "APP_BIND_ADDRESS": "127.0.0.1",
        "APP_PORT": str(app_port),
        "PROXY_NETWORK_NAME": proxy_network_name,
        "PROXY_NETWORK_EXTERNAL": "true" if proxy_network_external else "false",
    }
    return values, bootstrap_password or None


def write_env_file(values, destination):
    destination.write_text("".join(f"{key}={values[key]}\n" for key in sorted(values)), encoding="utf-8")
    destination.chmod(0o600)


def create_archive(destination):
    excluded = {".git", ".env", ".venv", "staticfiles", "__pycache__"}
    with tarfile.open(destination, "w:gz") as archive:
        for path in ROOT.rglob("*"):
            relative = path.relative_to(ROOT)
            if any(part in excluded for part in relative.parts):
                continue
            if path.is_file() and not path.is_symlink():
                archive.add(path, arcname=str(relative), recursive=False)


def remote_command(target, command):
    return ssh(target, command, capture=True)


def backup_existing(target, has_existing):
    if not has_existing:
        return None
    compose = f"cd {REMOTE_DIR} && docker compose --env-file .env -f compose.yml"
    running = remote_command(target, f"{compose} ps --status running -q db").stdout.strip()
    if not running:
        raise InstallError("Eine bestehende Installation wurde gefunden, aber PostgreSQL läuft nicht; Upgrade abgebrochen.")
    backup_name = (
        f"wgboard-pre-upgrade-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-"
        f"{secrets.token_hex(4)}.sql"
    )
    command = (
        f"cd {REMOTE_DIR} && umask 077 && mkdir -p backups && "
        f"docker compose --env-file .env -f compose.yml exec -T db "
        f"sh -c 'pg_dump -U \"$POSTGRES_USER\" \"$POSTGRES_DB\"' > backups/{backup_name}"
    )
    ssh(target, command)
    return backup_name


def restore_backup(target, backup_name):
    compose = f"cd {REMOTE_DIR} && docker compose --env-file .env -f compose.yml"
    ssh(target, f"{compose} stop app")
    ssh(
        target,
        f"{compose} exec -T db sh -c "
        "'psql -v ON_ERROR_STOP=1 -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" "
        "-c \"DROP SCHEMA public CASCADE; CREATE SCHEMA public;\"'",
    )
    ssh(
        target,
        f"{compose} exec -T db sh -c "
        "'psql -v ON_ERROR_STOP=1 -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\"' "
        f"< {REMOTE_DIR}/backups/{backup_name}",
    )


def install():
    contexts = docker_contexts()
    print("Verfügbare Docker Contexts: " + ", ".join(contexts))
    context = input("SSH Docker Context: ").strip()
    if context not in contexts:
        raise InstallError("Der eingegebene Docker Context ist nicht in der Context-Liste.")
    target = context_target(context)

    run(["docker", "--context", context, "info"], capture=True)
    compose_version = ssh(target, "docker compose version --short", capture=True).stdout.strip()
    validate_compose_version(compose_version)
    ssh(target, "ss -H -ltn", capture=True)

    domain = validate_domain(input("Dashboard-Domain (z. B. wgboard.example.com): "))
    deployment = ask_choice(
        "Wie wird HTTPS bereitgestellt?",
        [
            "Caddy mit Let's Encrypt (benötigt freie Host-Ports 80 und 443)",
            "Vorhandener Reverse Proxy als Host-Dienst",
            "Vorhandener Reverse Proxy in Docker (externe Docker-Netzwerkverbindung)",
        ],
    )
    proxy_network_name = "wgboard-proxy"
    proxy_network_external = False
    if deployment == 2:
        proxy_network_external = True
        proxy_network_name = input("Name des gemeinsamen Docker-Netzwerks: ").strip()
        if not NETWORK_RE.fullmatch(proxy_network_name):
            raise InstallError("Der Docker-Netzwerkname enthält nicht unterstützte Zeichen.")
        run(["docker", "--context", context, "network", "inspect", proxy_network_name], capture=True)
    if deployment == 2:
        app_port = 8080
    else:
        while True:
            raw_port = input("Lokaler App-Port [8080]: ").strip() or "8080"
            if raw_port.isdigit() and 1024 <= int(raw_port) <= 65535:
                app_port = int(raw_port)
                break
            print("Bitte einen Port zwischen 1024 und 65535 eingeben.")

    ports = listening_ports(target) | published_ports(context)
    required_ports = set() if deployment == 2 else {app_port}
    if deployment == 0:
        required_ports.update({80, 443})
    conflicts = sorted(required_ports & ports)
    if conflicts:
        raise InstallError(
            "Portkonflikt auf dem Docker-Host: "
            + ", ".join(map(str, conflicts))
            + ". Wähle einen freien App-Port oder den vorhandenen Reverse Proxy."
        )

    old_env = remote_env(target)
    email = None
    if old_env is None:
        email = validate_email(input("E-Mail des ersten Admins: "))

    env_values, initial_password = make_env(
        old_env,
        domain,
        app_port,
        email or "",
        proxy_network_name,
        proxy_network_external,
    )
    existing = ssh(target, f"test -f {REMOTE_DIR}/compose.yml", check=False).returncode == 0
    backup_name = backup_existing(target, existing)

    ssh(target, f"mkdir -p {REMOTE_DIR} && chmod 700 {REMOTE_DIR}")
    with tempfile.TemporaryDirectory(prefix="wgboard-install-") as temp_dir:
        temp = Path(temp_dir)
        archive_path = temp / "release.tar.gz"
        env_path = temp / ".env"
        create_archive(archive_path)
        write_env_file(env_values, env_path)
        run(["scp", "-q", str(archive_path), f"{target}:{REMOTE_DIR}/.release.tar.gz"])
        run(["scp", "-q", str(env_path), f"{target}:{REMOTE_DIR}/.env"])
        ssh(
            target,
            f"chmod 600 {REMOTE_DIR}/.env && "
            f"tar -xzf {REMOTE_DIR}/.release.tar.gz -C {REMOTE_DIR} && "
            f"rm -f {REMOTE_DIR}/.release.tar.gz",
        )

    profile = " --profile caddy" if deployment == 0 else ""
    proxy_override = " -f compose.docker-proxy.yml" if deployment == 2 else ""
    try:
        bootstrap_command = (
            f"cd {REMOTE_DIR} && docker compose --env-file .env -f compose.yml --profile bootstrap "
            "build app bootstrap && "
            "docker compose --env-file .env -f compose.yml --profile bootstrap up -d --wait db && "
            "docker compose --env-file .env -f compose.yml --profile bootstrap run --rm --no-deps bootstrap"
        )
        bootstrap = ssh(target, bootstrap_command, check=False, capture=True)
        if bootstrap.returncode:
            detail = (bootstrap.stderr or "").strip()
            raise InstallError(f"Datenbankmigration oder Admin-Initialisierung fehlgeschlagen.{': ' + detail if detail else ''}")
        command = (
                f"cd {REMOTE_DIR} && docker compose --env-file .env -f compose.yml{proxy_override}{profile} "
            "up -d --build --wait --wait-timeout 180"
        )
        result = ssh(target, command, check=False, capture=True)
        if result.returncode:
            detail = (result.stderr or "").strip()
            raise InstallError(f"Docker Compose konnte die Anwendung nicht erfolgreich starten.{': ' + detail if detail else ''}")
    except InstallError as install_error:
        if backup_name:
            print("Upgrade fehlgeschlagen; stelle das vorherige Datenbank-Backup wieder her.", file=sys.stderr)
            try:
                restore_backup(target, backup_name)
            except InstallError as restore_error:
                raise InstallError(
                    f"Migration fehlgeschlagen und Backup-Wiederherstellung nicht erfolgreich: {restore_error}"
                ) from restore_error
        raise install_error

    if "BOOTSTRAP_ADMIN_PASSWORD" in env_values:
        sanitized = {key: value for key, value in env_values.items() if key != "BOOTSTRAP_ADMIN_PASSWORD"}
        with tempfile.TemporaryDirectory(prefix="wgboard-secrets-") as temp_dir:
            env_path = Path(temp_dir) / ".env"
            write_env_file(sanitized, env_path)
            run(["scp", "-q", str(env_path), f"{target}:{REMOTE_DIR}/.env"])
        ssh(target, f"chmod 600 {REMOTE_DIR}/.env")

    print(f"\nWGboard läuft für https://{domain}")
    if deployment == 1:
        print(f"Reverse-Proxy-Upstream: http://127.0.0.1:{app_port}")
    if deployment == 2:
        print(f"Reverse-Proxy-Upstream: http://app:8000 (Docker-Netzwerk {proxy_network_name})")
    if initial_password:
        print(f"Admin-Benutzer: {env_values['BOOTSTRAP_ADMIN_EMAIL']}")
        print(f"Einmaliges Startpasswort: {initial_password}")
        print("Bitte jetzt anmelden und das Passwort im Admin-Bereich ändern.")
    if backup_name:
        print(f"Vor-Migrations-Backup: {REMOTE_DIR}/backups/{backup_name}")


if __name__ == "__main__":
    try:
        install()
    except (InstallError, KeyboardInterrupt) as error:
        print(f"\nInstallation abgebrochen: {error}", file=sys.stderr)
        sys.exit(1)
