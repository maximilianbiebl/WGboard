# WGboard

WGboard is the starting point for a private, responsive household dashboard. The repository currently contains the secure web foundation, shared/personal list and calendar storage, and the first GlassOS-style dashboard layout. The dashboard calendar supports date selection, month navigation, and shared event creation. External providers (weather, transit, music, cloud photos, CalDAV/WebDAV and task services) are not connected yet; they should be added through server-side integration modules rather than browser-side credentials or executable user input.

## Install on a remote Docker host

The interactive installer runs on the machine where you cloned this repository. It deploys over an SSH-backed Docker Context; it does not expose the Docker API over TCP.

1. Install Docker CLI and Compose v2.33 or later on both the installer machine and the Docker host. Configure an SSH Docker Context, for example:

   ```sh
   docker context create wgboard-host --docker host=ssh://user@server.example.com
   ```

2. Ensure SSH host-key verification is configured and the remote account can use Docker without a password prompt. Point the domain's DNS record at the server.
3. Run:

   ```sh
   python3 install.py
   ```

4. Choose the SSH Docker Context, domain and HTTPS mode. Caddy mode needs free host ports 80 and 443 for automatic Let's Encrypt certificates. For a host-based reverse proxy, WGboard binds to `127.0.0.1` on the selected app port; preserve the `Host` header and pass `X-Forwarded-Proto: https`. For a Dockerized proxy, select its existing shared Docker network; the installer does not publish an app port, and the proxy reaches the app at `http://wgboard-backend:8000` on that network.

The installer checks listening and Docker-published ports before deployment. On upgrades it first creates a PostgreSQL dump under `/opt/wgboard/backups`, then starts the new version so Django can apply versioned migrations. If startup fails, it attempts to restore the previous database dump. Secret configuration is transferred over SSH and stored in `/opt/wgboard/.env` with owner-only permissions; after the initial admin is created, the bootstrap password is removed from that file and the one-off container is deleted. Credentials are never included in the repository or release archive.

The SSH user needs permission to write `/opt/wgboard` and run Docker Compose. The first install generates a one-time administrator password and prints it once. Sign in at `https://<domain>/login/`; the Django admin is at `/admin/`. Failed logins are throttled, sessions and CSRF cookies are HTTPS-only, and list/calendar writes require authentication, CSRF validation, server-side validation and optimistic version checks.

## Standalone and offline lists

The shared shopping, to-do, movie and bucket lists are available at `/lists/shopping/`, `/lists/todo/`, `/lists/movie/` and `/lists/bucket/`. Each kind also has a private view at `/lists/personal/<kind>/`, filtered server-side to the signed-in user. On a supported browser, visit WGboard over HTTPS while signed in and install it from the browser's app menu to use its offline shell. Only shared shopping and to-do items are saved in that browser's local storage; personal lists, movie and bucket lists require a connection. Calendar data, credentials and API responses are not cached. New shared shopping/to-do items and completion or approval changes made offline are queued and synchronized when a connection returns. If the server version changed in the meantime, the list asks whether to keep the server version or retry the local change against the latest version. Signing out clears the local list cache and pending changes for that browser.

## Local checks

```sh
python3 -m pip install -r requirements.txt
DJANGO_SETTINGS_MODULE=wgboard.test_settings python3 manage.py check
DJANGO_SETTINGS_MODULE=wgboard.test_settings python3 manage.py test
python3 -m unittest test_install
```

The app expects PostgreSQL and the required configuration in environment variables. `.env.example` documents the variables; do not copy it to a public or committed file with real credentials.
