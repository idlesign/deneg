# Installing deneg

## With UMA

Run this as a regular user with sudo access:

```bash
curl -fsSL https://raw.githubusercontent.com/idlesign/deneg/HEAD/install.sh | sh
```

The script installs [UMA](https://upmyapp.readthedocs.io/) if needed.
Set the password for `admin`, create your everyday account and open [localhost:8000](http://localhost:8000/).
To update, run the same command again or use **Settings → Update** as an administrator.

To disable updates from Settings, set `update: false` in `/opt/uma/apps/deneg/local.yml`.
You can still run `uma up deneg`.

### Access from your home network

By default, Deneg listens only on this computer. To use HTTPS on a LAN,
replace the example address with the server's IP:

```bash
uma configure deneg --set network.bind=192.168.1.15 --set network.port=8443
```

Open `https://192.168.1.15:8443`. To use `https://deneg.local:8443` instead,
add `--set network.mdns=true` to the command. A separate name keeps Deneg's
cookies apart from other applications on the same server. See
[UMA network settings](https://upmyapp.readthedocs.io/en/latest/users_and_administrators/administration/#network-access)
for Avahi and certificate trust.

For a new installation, pass the same options to the installer:

```bash
curl -fsSL https://raw.githubusercontent.com/idlesign/deneg/HEAD/install.sh | sh -s -- \
    --set network.bind=192.168.1.15 --set network.port=8443 --set network.mdns=true
```

### Restore on a new server

Stop the old service and copy `state/`, `generated/` and `.env.local` (if present)
from `/opt/deneg/` to `/var/backups/deneg/` on the new server, preserving
[ownership and permissions](https://upmyapp.readthedocs.io/en/latest/users_and_administrators/applications/#restore-a-backup-on-a-new-installation).
Check any storage, database and TLS paths in `.env.local`.
Restore the backup during the first installation of Deneg:

```bash
uma up pypi:deneg --restore /var/backups/deneg
```

Reapply any LAN settings for the new server and sign in with your existing account.

## Without systemd

From a checkout, with Python 3.12+, uv and [makeapp](https://pypi.org/project/makeapp/):

```bash
ma up --tool
deneg-bootstrap
deneg serve
```

Open [localhost:8000](http://localhost:8000/). For noninteractive setup, pass
`DENEG_ADMIN_PASSWORD`, `DENEG_INIT_USERNAME` and `DENEG_INIT_PASSWORD` in the environment.
When running `deneg-bootstrap` directly, `--username` can replace `DENEG_INIT_USERNAME`.
Do not save these passwords in the runtime configuration.

## Configuration

For application overrides, edit `/opt/deneg/.env.local` and run `uma restart deneg`.
Remove any network overrides there before using `uma configure`: they take precedence.
For a standalone installation, use `.env.development` in the directory where you run the commands.

- `DENEG_HOST` is the bind IP and `DENEG_PORT` is the port. The defaults are `127.0.0.1` and `8000`.
- HTTP is allowed only on loopback. For network access, set the bind IP and
  `DENEG_ALLOWED_HOSTS`, `DENEG_TLS_CERT` and `DENEG_TLS_KEY`.
- SQLite is the default. For PostgreSQL, set `DENEG_DB_NAME`, `DENEG_DB_HOST`, `DENEG_DB_USER`
  and `DENEG_DB_PASSWORD`. Set `DENEG_DB_PORT` if it differs from `5432`.

## Data backups

For file-based SQLite databases, open **Settings → Data backups** as an administrator and choose
**Create backup**. Once the copy appears in the list, select its file name to download it.
Deneg makes a checked copy without stopping the ledger. It reuses the latest copy if the
database has not changed and keeps the seven newest completed backups in the `backups` folder
of `DENEG_STORAGE_DIR` (`/opt/deneg/state/backups` for the systemd installation).
Backups are manual; keep a downloaded copy on another device.
