# LocalHub 0.3.0-beta.1

## Fresh installation

Use Python 3.10+ and `./start.sh` (Linux/macOS) or `start.bat` (Windows).
The starter creates a virtual environment and launches `supervisor.py`, which owns
one application process. Both must run as the same user with write access to the
checkout and data directory. Do not start another `main.py` on the same instance.

Open <http://127.0.0.1:8090/login>. Read the generated initial password from
`~/localhub/data/INITIAL_PASSWORD.txt` (or your `LOCALHUB_DATA_DIR`). Complete the
wizard: server name, language, new password, optional `Name | http://host:port`
service links. Empty services are valid; no containers, disks or services from
the author's server are assumed. The temporary password file is removed only
after successful setup. Enable 2FA separately in Settings.

Existing installations with `auth.json` retain their account, services, 2FA and
preferences and do not repeat the wizard. Back up the existing instance before
installing the beta. Install the new `requirements.txt` in its virtual environment
before the first beta launch; `cryptography` is now required.

## Configuration

Copy [localhub.cfg.example](../localhub.cfg.example) to `~/.config/localhub.cfg`.
An explicit `LOCALHUB_CFG` can select another file. Environment settings:

| Variable | Purpose / default |
| --- | --- |
| `LOCALHUB_DATA_DIR` | Private instance data; `~/localhub/data` |
| `LOCALHUB_HOST_IP` | Advertised/server interface; `127.0.0.1` |
| `LOCALHUB_BIND_HOST` | Optional listener override; otherwise host IP |
| `LOCALHUB_PORT` | HTTP port; `8090` |
| `LOCALHUB_ALLOWED_HOSTS` | Explicit comma-separated hostnames/IPs for DNS/proxy |
| `LOCALHUB_SECURE_COOKIES` | Set `1` with HTTPS-only access |
| `LOCALHUB_SSH_PORT` | SSH inspection port; `22` |
| `LOCALHUB_OLLAMA_URL` | Ollama API; `http://127.0.0.1:11434` |
| `LOCALHUB_STACKS_DIR` | Compose/install directory; configured home + `/infra` |
| `LOCALHUB_DISK_PATHS` | Comma-separated disk mount paths; system root |
| `LOCALHUB_BACKUP_DIR` | Manual backup directory; `~/localhub_backups` |
| `LOCALHUB_GRAFANA_CONTAINER` | Explicit password reset target (also Dockge/OpenWebUI equivalents) |

The dashboard Docker restart whitelist starts empty. Set `docker_whitelist` in
your own config. Service reset discovers a unique Compose service container or
requires an explicit mapping; ambiguous matches are rejected. Installing Docker
or Ollama is optional. Missing tools must not prevent login or initial setup.

## Updates and recovery

1. Keep a private independent backup of the checkout, data, config and virtual
   environment before changing a real server. Record how it is started.
2. In Panel Updates, select your trusted GitHub repository and release.
   **Update** downloads and validates into staging; running code is unchanged.
3. **Restart** asks the supervisor to drain and stop the app, snapshot current
   managed files and settings, apply the candidate, and check its boot nonce and
   `/healthz`. Only a successful startup becomes the accepted release.
4. A failed startup restores previous code automatically. A guardian restarted
   after interruption first restores the unaccepted transaction. The **Rollback**
   button restores the immediately previous accepted code version on request.
5. User data is preserved on rollback. The private settings snapshot is for
   deliberate operator recovery, not an automatic database downgrade. Retained
   old code and settings live under `DATA/updates/<transaction-id>/`.

Dependencies are not installed by the updater. A candidate that cannot import
required routes with the current environment is rejected before activation.
Read the trusted release notes and install compatible dependencies in the venv
before retrying; dependency downgrades are an operator action.

Normal service startup should invoke `venv/bin/python supervisor.py`, with the
checkout as its working directory and your instance environment configured.
For a stopped instance with damaged application files, the independent runner is:

```bash
/path/to/venv/bin/python /private/data/updates/runner/supervisor.py --root /path/to/localhub --data /private/data
```

Stop your service manager first to avoid duplicate guardians. An interrupted
`applying`/`verifying` transaction is restored before launching the application.
To request rollback of an accepted release while the guardian is running:

```bash
cd /path/to/localhub
venv/bin/python -c "from release_manager import Releases; Releases('/path/to/localhub', '/private/data').request('rollback')"
```

On Windows use `venv\Scripts\python.exe` instead. If backup verification fails,
the app remains stopped. Preserve the update directory and restore your known
good independent backup; inspect `DATA/localhub.log` and
`DATA/updates/last_error.json`. Do not repeatedly overwrite the damaged backup.

Updates retain recovery snapshots; automatic retention deletion is intentionally
absent in this beta. Monitor free disk space. Startup checks cover process health,
not every external service. This beta does not implement multi-host updates,
automatic dependency rollback or isolated guest data.

## Chat model selection

The selector uses installed Ollama model capabilities and excludes embedding-only
and reranking models, including renamed models. Old Ollama versions fall back to
model metadata/name checks. Only chat models are sent to `/api/chat`. A removed
history model requires a fresh selection; no chat-capable models disables Send.
Model capability checks read metadata and do not load a model into GPU memory.
