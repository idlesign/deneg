# Installing deneg

## Linux with systemd

Requires systemd, system Python 3.12+, [uv](https://docs.astral.sh/uv/), curl, sudo,
and util-linux (`flock` and `setpriv`).
To install from GitHub, also install gettext and run as a regular user:

```bash
curl -fsSL https://raw.githubusercontent.com/idlesign/deneg/HEAD/install.sh | sh -s -- --from-github
```

To install a PyPI release, use the installer from the matching Git tag without `--from-github`.
Set the password for `admin` (the Deneg administrator), then choose a username and password
for everyday use. Open [localhost:8000](http://localhost:8000/) and sign in with the regular account.

- `--port PORT` sets the port on first install.
- `--no-autostart` leaves the service stopped and disabled. To start it and enable autostart, run
  `sudo systemctl enable --now deneg.service`.

To update from the shell, rerun the installer. It keeps existing network settings even if
`--port` or `--lan` is passed.

To update from the browser, sign in as a superuser and use **Settings → Update**. The installer adds
the update service automatically, including when rerun on an existing installation. Deneg
keeps serving while the new version is being prepared and briefly stops to switch versions.
After the restart, the page shows the result and the installed version.
If an update fails, see `sudo journalctl -u deneg-update.service`. Database changes are not
rolled back after a failed migration.

### Local network over HTTPS

Install OpenSSL 3 and add `--lan` on first install:

```bash
curl -fsSL https://raw.githubusercontent.com/idlesign/deneg/HEAD/install.sh | sh -s -- --from-github --lan
```

Deneg listens on all IPv4 interfaces. The installer uses the machine's non-loopback
IPv4 addresses in the certificate and in Django's allowed hosts. Use `--lan HOST` to
specify a different IPv4 address or a stable name that resolves via your local DNS.

Open one of the printed HTTPS URLs (port 8443 by default) after adding the public CA certificate
`/opt/deneg/config/tls-ca.crt` to the trusted roots on each client. Copy only the CA certificate,
never either private key. Restrict incoming connections to your local network in the firewall.
Updates preserve the TLS files. Renew the server certificate before it expires after one year.

To supply a matching, already trusted certificate and key instead, use
`--lan HOST CERTIFICATE PRIVATE_KEY`; this does not require OpenSSL.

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

For the Linux service, edit `/opt/deneg/config/.env.production` and run `sudo systemctl restart deneg.service`.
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
