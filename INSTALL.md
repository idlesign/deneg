# Installing deneg

## Linux with systemd

Requires systemd, system Python 3.12+, [uv](https://docs.astral.sh/uv/), curl and sudo.
To install from GitHub, also install gettext and run as a regular user:

```bash
curl -fsSL https://raw.githubusercontent.com/idlesign/deneg/HEAD/install.sh | sh -s -- --from-github
```

Omit `--from-github` to install a PyPI release. Set a password for `user` and open
[localhost:8000](http://localhost:8000/).

- `--port PORT` sets the port on first install.
- `--lan HOST CERTIFICATE PRIVATE_KEY` enables HTTPS on port 8443 by default. Use a certificate
  that matches `HOST` and is trusted by your clients. Open `https://HOST:8443/` or use the chosen port.
- `--no-autostart` leaves the service stopped and disabled. To start it and enable autostart, run
  `sudo systemctl enable --now deneg.service`.

To update, back up the database and rerun the installer without `--port` or `--lan`.
The installer does not roll back database changes after a failed update.

## Without systemd

From a checkout, with Python 3.12+, uv and [makeapp](https://pypi.org/project/makeapp/):

```bash
ma up --tool
deneg-bootstrap
deneg serve
```

Open [localhost:8000](http://localhost:8000/). Use `DENEG_INIT_PASSWORD` for noninteractive setup;
do not save it in the runtime configuration.

## Configuration

For the Linux service, edit `/opt/deneg/config/.env.production` and run `sudo systemctl restart deneg.service`.
For a standalone installation, use `.env.development` in the directory where you run the commands.

- `DENEG_HOST` is the bind IP and `DENEG_PORT` is the port. The defaults are `127.0.0.1` and `8000`.
- Use `--lan` for network access. To configure HTTPS manually, set `DENEG_ALLOWED_HOSTS`,
  `DENEG_TLS_CERT` and `DENEG_TLS_KEY`, and remove `DENEG_LOCAL_HTTP` if set.
- SQLite is the default. For PostgreSQL, set `DENEG_DB_NAME`, `DENEG_DB_HOST`, `DENEG_DB_USER`
  and `DENEG_DB_PASSWORD`. Set `DENEG_DB_PORT` if it differs from `5432`.
