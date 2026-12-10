#!/bin/sh
set -eu
umask 022

usage() {
    cat <<"USAGE"
Usage: install.sh [--from-github] [--port PORT] [--no-autostart]
                  [--lan HOST CERTIFICATE PRIVATE_KEY]

Install or update deneg on Linux with systemd. The default source is PyPI.
--from-github builds the current GitHub source instead and requires gettext.
Run as a regular user with sudo access. First-time setup prompts for a ledger password.
The default port is 8000 on loopback or 8443 with --lan. Use --port to override it.
--lan serves HTTPS with a certificate trusted by your clients.
--no-autostart installs the service without enabling or starting it.
USAGE
}

fail() {
    printf "install.sh: %s\n" "$1" >&2
    exit 1
}

autostart=1
from_github=0
lan_host=
port_override=

while [ "$#" -gt 0 ]; do
    case "$1" in
        --from-github)
            from_github=1
            shift
            ;;
        --no-autostart)
            autostart=0
            shift
            ;;
        --port)
            [ "$#" -ge 2 ] || fail "--port requires a port number"
            case "$2" in
                ""|*[!0-9]*) fail "--port must be a number from 1 to 65535" ;;
            esac
            [ "$2" -ge 1 ] 2>/dev/null && [ "$2" -le 65535 ] || fail "--port must be a number from 1 to 65535"
            port_override=$2
            shift 2
            ;;
        --lan)
            [ "$#" -ge 4 ] || fail "--lan requires HOST CERTIFICATE PRIVATE_KEY"
            lan_host=$2
            case "$lan_host" in
                ""|.*|*[!a-zA-Z0-9.-]*) fail "use a hostname or IPv4 address for HOST" ;;
            esac
            [ -f "$3" ] && [ -r "$3" ] || fail "certificate is not readable"
            [ -f "$4" ] && [ -r "$4" ] || fail "private key is not readable"
            certificate=$(readlink -f -- "$3")
            private_key=$(readlink -f -- "$4")
            shift 4
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            fail "unknown argument: $1"
            ;;
    esac
done

[ "$(id -u)" -ne 0 ] || fail "run without sudo; the installer asks for it when needed"
[ -d /run/systemd/system ] || fail "a systemd-based Linux installation is required"
/usr/bin/python3 -I -c "import sys; sys.exit(sys.version_info < (3, 12))" || fail "system Python 3.12+ is required"

for command_name in uv sudo; do
    command -v "$command_name" >/dev/null || fail "$command_name is required"
done

app_dir=/opt/deneg
config_dir=$app_dir/config
config_file=$config_dir/.env.production
state_dir=$app_dir/state
bundle_dir=$app_dir/bundle
runtime_dir=$bundle_dir/deneg
bin_dir=$app_dir/bin
unit=deneg.service
unit_file=/etc/systemd/system/$unit

listen_host=127.0.0.1
listen_port=${port_override:-8000}
if [ -n "$lan_host" ]; then
    listen_host=0.0.0.0
    listen_port=${port_override:-8443}
fi

# Do not initialize a new ledger in place of data from the previous layout.
if { ! sudo test -e "$config_file" && sudo test -e /etc/deneg/.env.production; } ||
    { ! sudo test -d "$state_dir" && sudo test -e /var/lib/deneg/deneg.sqlite3; }; then
    fail "existing deneg configuration or data found outside $app_dir; back it up before moving it"
fi

if sudo test -e "$config_file"; then
    if [ -n "$lan_host" ] || [ -n "$port_override" ]; then
        fail "configuration already exists; edit $config_file to change network settings"
    fi
elif [ "$autostart" -eq 1 ]; then
    if ! /usr/bin/python3 -I - "$listen_host" "$listen_port" <<"PY"
import socket
import sys

host, port = sys.argv[1:]

try:

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, int(port)))
        listener.listen(1)

except OSError as error:
    raise SystemExit(error.strerror) from None
PY
    then
        fail "cannot listen on $listen_host:$listen_port; choose another port with --port PORT"
    fi
fi

bundle=$(mktemp -d)
staged_dir=
updating=0
committed=0
restart_previous=0
was_enabled=0
unit_touched=0
enablement_touched=0
static_touched=0
start_attempted=0
schema_may_have_changed=0

run_deneg() {
    sudo --preserve-env=DENEG_INIT_PASSWORD -u deneg sh -eu -c '
        cd "$1"
        shift
        umask 077
        export PYTHON_ENV=production
        exec "$@"
    ' sh "$config_dir" "$@"
}

restore_installation() {
    if [ "$start_attempted" -eq 1 ]; then
        sudo systemctl stop "$unit" || return 1
    fi

    if sudo test -e "$staged_dir/previous"; then
        if sudo test -e "$runtime_dir"; then
            sudo mv -T -- "$runtime_dir" "$staged_dir/deneg" || return 1
        fi
        sudo mv -T -- "$staged_dir/previous" "$runtime_dir" || return 1
    fi

    if [ "$unit_touched" -eq 1 ]; then
        sudo cp -a --remove-destination -- "$staged_dir/previous.service" "$unit_file" || return 1
        sudo systemctl daemon-reload || return 1
    fi

    if [ "$schema_may_have_changed" -eq 1 ]; then
        # A failed migration can leave changes even if Django did not record its completion.
        sudo systemctl disable --now "$unit" || return 1
        printf "%s\n" "install.sh: Database migrations may have run. The old service is stopped and disabled." \
            "Check the database against your backup before starting the previous version." >&2
        return 1
    fi

    if [ "$static_touched" -eq 1 ]; then
        run_deneg "$runtime_dir/bin/deneg" collectstatic --clear --noinput --verbosity 0 || return 1
    fi

    if [ "$enablement_touched" -eq 1 ] && [ "$was_enabled" -eq 1 ]; then
        sudo systemctl enable "$unit" || return 1
    fi

    if [ "$restart_previous" -eq 1 ]; then
        sudo systemctl start "$unit" || return 1
    fi
}

cleanup() {
    rm -rf -- "$bundle" || true

    if [ -n "$staged_dir" ]; then
        if [ "$committed" -eq 1 ] || [ "$updating" -eq 0 ] || restore_installation; then
            sudo rm -rf -- "$staged_dir" || true
        else
            printf "install.sh: Recovery files kept at %s\n" "$staged_dir" >&2
        fi
    fi
}

trap cleanup EXIT
trap "exit 1" HUP INT TERM

uv venv --relocatable --python /usr/bin/python3 "$bundle/venv"
if [ "$from_github" -eq 1 ]; then
    command -v curl >/dev/null || fail "curl is required with --from-github"
    command -v msgfmt >/dev/null || fail "gettext (msgfmt) is required with --from-github"

    source_dir=$bundle/source
    mkdir "$source_dir"
    curl -fsSL --proto "=https" -o "$bundle/deneg.tar.gz" https://github.com/idlesign/deneg/archive/HEAD.tar.gz
    tar -xzf "$bundle/deneg.tar.gz" --strip-components=1 -C "$source_dir"

    (
        cd "$source_dir"
        /usr/bin/python3 tools/build_ui.py
        messages=src/deneg/core/locale/ru/LC_MESSAGES/django
        msgfmt -o "$messages.mo" "$messages.po"
        UV_PROJECT_ENVIRONMENT="$bundle/venv" uv sync --locked --python /usr/bin/python3 \
            --no-dev --no-editable --refresh-package deneg --link-mode copy
    )
    unit_source=$source_dir/systemd/$unit
else
    uv pip install --no-config --default-index https://pypi.org/simple --python "$bundle/venv/bin/python" \
        --only-binary deneg --refresh-package deneg --link-mode copy deneg \
        || fail "could not install deneg from PyPI; use --from-github to install from source"

    unit_source=$bundle/$unit
    case "$0" in
        install.sh|*/install.sh)
            script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
            if [ -f "$script_dir/systemd/$unit" ]; then
                unit_source=$script_dir/systemd/$unit
            fi
            ;;
    esac

    if [ ! -f "$unit_source" ]; then
        command -v curl >/dev/null || fail "curl is required for installation without a checkout"
        curl -fsSL --proto "=https" -o "$unit_source" "https://raw.githubusercontent.com/idlesign/deneg/HEAD/systemd/$unit"
    fi
fi

[ -f "$unit_source" ] || fail "the systemd unit is missing"
[ -x "$bundle/venv/bin/deneg" ] && [ -x "$bundle/venv/bin/deneg-bootstrap" ] || fail "the deneg commands are missing"

if ! getent group deneg >/dev/null; then
    sudo groupadd --system deneg
fi
if ! getent passwd deneg >/dev/null; then
    sudo useradd --system --gid deneg --home-dir "$state_dir" --shell /usr/sbin/nologin deneg
fi

sudo install -d -o root -g root -m 0755 "$app_dir" "$bundle_dir" "$bin_dir"
sudo install -d -o root -g deneg -m 0750 "$config_dir"
sudo install -d -o deneg -g deneg -m 0700 "$state_dir"

first_url=
if ! sudo test -e "$config_file"; then
    secret=$(/usr/bin/python3 -I -c "import secrets; print(secrets.token_urlsafe(48))")
    {
        printf "DENEG_SECRET_KEY=%s\nDENEG_STORAGE_DIR=%s\n" "$secret" "$state_dir"
        printf "DENEG_HOST=%s\nDENEG_PORT=%s\n" "$listen_host" "$listen_port"

        if [ -n "$lan_host" ]; then
            printf "DENEG_ALLOWED_HOSTS=%s\n" "$lan_host"
            printf "DENEG_TLS_CERT=%s/tls-cert.pem\nDENEG_TLS_KEY=%s/tls-key.pem\n" "$config_dir" "$config_dir"
        else
            printf "DENEG_ALLOWED_HOSTS=localhost,127.0.0.1\nDENEG_LOCAL_HTTP=1\n"
        fi
    } > "$bundle/config"

    if [ -n "$lan_host" ]; then
        sudo install -o root -g deneg -m 0640 "$certificate" "$config_dir/tls-cert.pem"
        sudo install -o root -g deneg -m 0640 "$private_key" "$config_dir/tls-key.pem"
        first_url=https://$lan_host:$listen_port/
    else
        first_url=http://localhost:$listen_port/
    fi

    sudo install -o root -g deneg -m 0640 "$bundle/config" "$config_file"
fi

staged_dir=$(sudo mktemp -d "$bundle_dir/.install.XXXXXXXX")
candidate_bin=$staged_dir/deneg/bin
sudo chmod 0755 "$staged_dir"
sudo cp -a --no-preserve=ownership -- "$bundle/venv" "$staged_dir/deneg"

start_service=$autostart
if sudo test -e "$unit_file"; then
    updating=1
    sudo cp -a -- "$unit_file" "$staged_dir/previous.service"
    run_deneg "$candidate_bin/deneg" check
    migration_plan=$(run_deneg "$candidate_bin/deneg" showmigrations --plan --no-color) ||
        fail "could not read the migration plan; the service was not changed"

    if sudo systemctl is-enabled --quiet "$unit"; then
        was_enabled=1
    fi

    if sudo systemctl is-active --quiet "$unit"; then
        restart_previous=1
        sudo systemctl stop "$unit"
    elif [ "$was_enabled" -eq 0 ]; then
        start_service=0
    fi

    case "$migration_plan" in
        *"[ ]"*)
            schema_may_have_changed=1
            run_deneg "$candidate_bin/deneg" migrate --noinput
            ;;
    esac
else
    # When piped to sh, stdin carries the installer, not the password prompt.
    prompt_input=/dev/null
    if [ -t 0 ]; then
        prompt_input=/dev/stdin
    elif ( : </dev/tty ) 2>/dev/null; then
        prompt_input=/dev/tty
    fi
    run_deneg "$candidate_bin/deneg-bootstrap" < "$prompt_input"
fi

# A cached wheel can be older than files collected from the previous release.
static_touched=1
run_deneg "$candidate_bin/deneg" collectstatic --clear --noinput --verbosity 0

for entrypoint in deneg deneg-bootstrap; do
    sudo ln -sfnT -- "../bundle/deneg/bin/$entrypoint" "$bin_dir/$entrypoint"
done

if sudo test -e "$runtime_dir"; then
    sudo mv -T -- "$runtime_dir" "$staged_dir/previous"
fi
sudo mv -T -- "$staged_dir/deneg" "$runtime_dir"

unit_touched=1
sudo install -o root -g root -m 0644 "$unit_source" "$unit_file"
sudo systemctl daemon-reload

if [ "$autostart" -eq 0 ]; then
    enablement_touched=1
    sudo systemctl disable --now "$unit"
elif [ "$start_service" -eq 1 ]; then
    start_attempted=1
    if ! sudo systemctl start "$unit"; then
        if [ "$updating" -eq 0 ]; then
            sudo systemctl stop "$unit" || true
        fi
        fail "deneg did not start; see sudo journalctl -u deneg.service"
    fi

    if [ "$updating" -eq 0 ]; then
        sudo systemctl enable "$unit"
    fi
fi
committed=1

if [ "$updating" -eq 1 ]; then
    printf "%s\n" "deneg updated."
else
    printf "%s\n" "deneg installed."
fi

if [ "$start_service" -eq 0 ]; then
    printf "%s\n" "The service was not started. See INSTALL.md for the foreground command."
elif [ -n "$first_url" ]; then
    printf "Open: %s\n" "$first_url"
fi
