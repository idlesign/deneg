#!/bin/sh
set -eu
umask 022

usage() {
    cat <<"USAGE"
Usage: install.sh [--from-github] [--port PORT] [--no-autostart]
                  [--lan [HOST [CERTIFICATE PRIVATE_KEY]]]

Install or update deneg on Linux with systemd. The default source is PyPI.
--from-github builds the current GitHub source instead and requires gettext.
Run as a regular user with sudo access. First-time setup prompts for the admin password,
then the regular user's username and password.
The default port is 8000 on loopback or 8443 with --lan. Use --port to override it.
--lan serves HTTPS on all IPv4 interfaces. It detects local IPv4 addresses if HOST is omitted.
It generates a local CA and server certificate with OpenSSL 3 unless both TLS files are supplied.
--no-autostart installs the service without enabling or starting it.
USAGE
}

fail() {
    printf "install.sh: %s\n" "$1" >&2
    exit 1
}

generate_lan_tls() (
    umask 077
    openssl req -new -x509 -config /dev/null -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -noenc -sha256 -days 3650 -subj "/CN=Deneg LAN CA" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -addext "subjectKeyIdentifier=hash" -keyout "$bundle/tls-ca.key" -out "$bundle/tls-ca.crt" || exit 1
    openssl req -new -x509 -config /dev/null -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -noenc -sha256 -days 365 -subj "/CN=Deneg LAN" -CA "$bundle/tls-ca.crt" -CAkey "$bundle/tls-ca.key" \
        -addext "basicConstraints=critical,CA:FALSE" -addext "keyUsage=critical,digitalSignature" \
        -addext "extendedKeyUsage=serverAuth" -addext "subjectAltName=$lan_san" \
        -keyout "$bundle/tls-key.pem" -out "$bundle/tls-cert.pem"
)

autostart=1
from_github=0
lan=0
lan_host=
certificate=
private_key=
port_override=
web_update=0

# Only the installed systemd unit uses this mode. Its request has no arguments.
if [ "$#" -eq 1 ] && [ "$1" = "--web-update" ]; then
    web_update=1
    shift
fi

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
            [ "$lan" -eq 0 ] || fail "--lan can only be used once"
            lan=1
            shift
            case "${1-}" in
                ""|-*) ;;
                *) lan_host=$1; shift ;;
            esac
            case "${1-}" in
                ""|-*) ;;
                *)
                    case "${2-}" in
                        ""|-*) fail "supply both CERTIFICATE and PRIVATE_KEY with --lan HOST" ;;
                    esac
                    certificate=$1
                    private_key=$2
                    shift 2
                    ;;
            esac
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

if [ "$web_update" -eq 1 ]; then
    [ "$(id -u)" -eq 0 ] || fail "--web-update requires root"
    privilege_tool=setpriv
else
    [ "$(id -u)" -ne 0 ] || fail "run without sudo; the installer asks for it when needed"
    privilege_tool=sudo
fi
[ -d /run/systemd/system ] || fail "a systemd-based Linux installation is required"
/usr/bin/python3 -I -c "import sys; sys.exit(sys.version_info < (3, 12))" || fail "system Python 3.12+ is required"

for command_name in "$privilege_tool" flock; do
    command -v "$command_name" >/dev/null || fail "$command_name is required"
done

as_root() {
    # The systemd updater is already root and runs with NoNewPrivileges enabled.
    if [ "$web_update" -eq 1 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

as_deneg() {
    if [ "$web_update" -eq 1 ]; then
        setpriv --reuid=deneg --regid=deneg --init-groups --reset-env --no-new-privs -- "$@"
    else
        sudo --preserve-env=DENEG_ADMIN_PASSWORD,DENEG_INIT_USERNAME,DENEG_INIT_PASSWORD -u deneg "$@"
    fi
}

app_dir=/opt/deneg
config_dir=$app_dir/config
config_file=$config_dir/.env.production
state_dir=$app_dir/state
bundle_dir=$app_dir/bundle
runtime_dir=$bundle_dir/deneg
bin_dir=$app_dir/bin
unit=deneg.service
unit_file=/etc/systemd/system/$unit

if [ "$web_update" -eq 1 ]; then
    uv_tool=$bin_dir/uv
    [ -x "$uv_tool" ] && [ -f "$config_file" ] && [ -f "$unit_file" ] && [ -x "$runtime_dir/bin/deneg" ] ||
        fail "the systemd installation is incomplete"
else
    uv_tool=$(command -v uv) || fail "uv is required"
    uv_tool=$(readlink -f -- "$uv_tool")
    as_root install -d -o root -g root -m 0755 "$app_dir" "$bundle_dir" "$bin_dir"
fi

exec 9< "$bundle_dir"
flock -n 9 || fail "another installation or update is running"

if [ "$web_update" -eq 1 ]; then
    systemctl is-active --quiet "$unit" || fail "deneg is not running"
fi

listen_host=127.0.0.1
listen_port=${port_override:-8000}
if [ "$lan" -eq 1 ]; then
    listen_host=0.0.0.0
    listen_port=${port_override:-8443}
fi

# Do not initialize a new ledger in place of data from the previous layout.
if { ! as_root test -e "$config_file" && as_root test -e /etc/deneg/.env.production; } ||
    { ! as_root test -d "$state_dir" && as_root test -e /var/lib/deneg/deneg.sqlite3; }; then
    fail "existing deneg configuration or data found outside $app_dir; back it up before moving it"
fi

if as_root test -e "$config_file"; then
    if [ "$lan" -eq 1 ] || [ -n "$port_override" ]; then
        printf "Keeping %s; --lan and --port only apply to new configurations.\n" "$config_file" >&2
    fi
    lan=0
elif [ "$web_update" -eq 1 ]; then
    fail "the systemd configuration is missing"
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

if [ "$lan" -eq 1 ]; then
    if [ -n "$certificate" ]; then
        [ -f "$certificate" ] && [ -r "$certificate" ] || fail "certificate is not readable"
        [ -f "$private_key" ] && [ -r "$private_key" ] || fail "private key is not readable"
    fi

    if [ -n "$lan_host" ]; then
        lan_host=${lan_host%.}
        case "$lan_host" in
            ""|0.0.0.0|.*|*[!a-zA-Z0-9.-]*) fail "use a hostname or reachable IPv4 address for HOST" ;;
            *[!0-9.]*) lan_san=DNS:$lan_host ;;
            *) lan_san=IP:$lan_host ;;
        esac
        lan_hosts=$lan_host
    else
        addresses=$(hostname -I) || fail "cannot list local IP addresses; pass --lan HOST"
        lan_hosts=
        lan_san=
        for address in $addresses; do
            case "$address" in
                0.0.0.0|127.*|*[!0-9.]*) continue ;;
            esac
            case ",$lan_hosts," in
                *",$address,"*) continue ;;
            esac
            lan_hosts=${lan_hosts:+$lan_hosts,}$address
            lan_san=${lan_san:+$lan_san,}IP:$address
        done
        [ -n "$lan_hosts" ] || fail "no LAN IPv4 addresses found; pass --lan HOST"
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
    as_deneg sh -eu -c '
        cd "$1"
        shift
        umask 077
        export PYTHON_ENV=production
        exec "$@"
    ' sh "$config_dir" "$@"
}

restore_installation() {
    if [ "$start_attempted" -eq 1 ]; then
        as_root systemctl stop "$unit" || return 1
    fi

    if as_root test -e "$staged_dir/previous"; then
        if as_root test -e "$runtime_dir"; then
            as_root mv -T -- "$runtime_dir" "$staged_dir/deneg" || return 1
        fi
        as_root mv -T -- "$staged_dir/previous" "$runtime_dir" || return 1
    fi

    if [ "$unit_touched" -eq 1 ]; then
        as_root cp -a --remove-destination -- "$staged_dir/previous.service" "$unit_file" || return 1
        as_root systemctl daemon-reload || return 1
    fi

    if [ "$schema_may_have_changed" -eq 1 ]; then
        # A failed migration can leave changes even if Django did not record its completion.
        as_root systemctl disable --now "$unit" || return 1
        printf "%s\n" "install.sh: Database migrations may have run. The old service is stopped and disabled." \
            "Check the database before starting the previous version." >&2
        return 1
    fi

    if [ "$static_touched" -eq 1 ]; then
        run_deneg "$runtime_dir/bin/deneg" collectstatic --clear --noinput --verbosity 0 || return 1
    fi

    if [ "$enablement_touched" -eq 1 ] && [ "$was_enabled" -eq 1 ]; then
        as_root systemctl enable "$unit" || return 1
    fi

    if [ "$restart_previous" -eq 1 ]; then
        as_root systemctl start "$unit" || return 1
    fi
}

cleanup() {
    rm -rf -- "$bundle" || true

    if [ -n "$staged_dir" ]; then
        if [ "$committed" -eq 1 ] || [ "$updating" -eq 0 ] || restore_installation; then
            as_root rm -rf -- "$staged_dir" || true
        else
            printf "install.sh: Recovery files kept at %s\n" "$staged_dir" >&2
        fi
    fi
}

trap cleanup EXIT
trap "exit 1" HUP INT TERM

generated_tls=0
if [ "$lan" -eq 1 ] && [ -z "$certificate" ]; then
    command -v openssl >/dev/null || fail "OpenSSL 3 is required for automatic LAN HTTPS"
    generate_lan_tls || fail "could not generate LAN TLS files; automatic LAN HTTPS requires OpenSSL 3"
    certificate=$bundle/tls-cert.pem
    private_key=$bundle/tls-key.pem
    generated_tls=1
fi

pypi_requirement=deneg
if [ "$web_update" -eq 1 ]; then
    installed_version=$(run_deneg "$runtime_dir/bin/python" -I -c 'from importlib.metadata import version; print(version("deneg"))')
    pypi_requirement="deneg>$installed_version"
    export UV_NO_CACHE=1
fi

"$uv_tool" venv --no-config --relocatable --python /usr/bin/python3 "$bundle/venv"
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
        UV_PROJECT_ENVIRONMENT="$bundle/venv" "$uv_tool" sync --locked --python /usr/bin/python3 \
            --no-dev --no-editable --refresh-package deneg --link-mode copy
    )
else
    if ! "$uv_tool" pip install --no-config --default-index https://pypi.org/simple --python "$bundle/venv/bin/python" \
        --only-binary :all: --prerelease disallow --refresh-package deneg --link-mode copy "$pypi_requirement"; then
        fail "could not install a matching deneg release from PyPI"
    fi
fi

[ -x "$bundle/venv/bin/deneg" ] && [ -x "$bundle/venv/bin/deneg-bootstrap" ] || fail "the deneg commands are missing"

if [ "$web_update" -eq 0 ]; then
    install_source=${source_dir:-}
    if [ -z "$install_source" ]; then
        case "$0" in
            install.sh|*/install.sh)
                install_source=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
                ;;
        esac
    fi

    for asset in install.sh "systemd/$unit" systemd/deneg-update.service systemd/deneg-update.path; do
        if [ -n "$install_source" ] && [ -f "$install_source/$asset" ]; then
            cp -- "$install_source/$asset" "$bundle/${asset##*/}"
        else
            command -v curl >/dev/null || fail "curl is required for installation without a checkout"
            curl -fsSL --proto "=https" -o "$bundle/${asset##*/}" "https://raw.githubusercontent.com/idlesign/deneg/HEAD/$asset"
        fi
    done

    if ! getent group deneg >/dev/null; then
        as_root groupadd --system deneg
    fi
    if ! getent passwd deneg >/dev/null; then
        as_root useradd --system --gid deneg --home-dir "$state_dir" --shell /usr/sbin/nologin deneg
    fi

    as_root install -d -o root -g deneg -m 0750 "$config_dir"
    as_root install -d -o deneg -g deneg -m 0700 "$state_dir"
fi

first_url=
if ! as_root test -e "$config_file"; then
    [ "$web_update" -eq 0 ] || fail "the systemd configuration is missing"
    secret=$(/usr/bin/python3 -I -c "import secrets; print(secrets.token_urlsafe(48))")
    {
        printf "DENEG_SECRET_KEY=%s\nDENEG_STORAGE_DIR=%s\n" "$secret" "$state_dir"
        printf "DENEG_HOST=%s\nDENEG_PORT=%s\n" "$listen_host" "$listen_port"

        if [ "$lan" -eq 1 ]; then
            printf "DENEG_ALLOWED_HOSTS=%s\n" "$lan_hosts"
            printf "DENEG_TLS_CERT=%s/tls-cert.pem\nDENEG_TLS_KEY=%s/tls-key.pem\n" "$config_dir" "$config_dir"
        else
            printf "DENEG_ALLOWED_HOSTS=localhost,127.0.0.1\n"
        fi
    } > "$bundle/config"

    if [ "$lan" -eq 1 ]; then
        as_root install -o root -g deneg -m 0640 "$certificate" "$config_dir/tls-cert.pem"
        as_root install -o root -g deneg -m 0640 "$private_key" "$config_dir/tls-key.pem"
        if [ "$generated_tls" -eq 1 ]; then
            as_root install -o root -g root -m 0600 "$bundle/tls-ca.key" "$config_dir/tls-ca.key"
            as_root install -o root -g root -m 0644 "$bundle/tls-ca.crt" "$config_dir/tls-ca.crt"
        fi
    else
        first_url=http://localhost:$listen_port/
    fi

    as_root install -o root -g deneg -m 0640 "$bundle/config" "$config_file"
fi

staged_dir=$(as_root mktemp -d "$bundle_dir/.install.XXXXXXXX")
candidate_bin=$staged_dir/deneg/bin
as_root chmod 0755 "$staged_dir"
as_root cp -a --no-preserve=ownership -- "$bundle/venv" "$staged_dir/deneg"

start_service=$autostart
if as_root test -e "$unit_file" && as_root test -x "$runtime_dir/bin/deneg"; then
    updating=1
    as_root cp -a -- "$unit_file" "$staged_dir/previous.service"
    run_deneg "$candidate_bin/deneg" check
    migration_plan=$(run_deneg "$candidate_bin/deneg" showmigrations --plan --no-color) ||
        fail "could not read the migration plan; the service was not changed"

    if as_root systemctl is-enabled --quiet "$unit"; then
        was_enabled=1
    fi

    if as_root systemctl is-active --quiet "$unit"; then
        restart_previous=1
        as_root systemctl stop "$unit"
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
    [ "$web_update" -eq 0 ] || fail "the systemd installation is incomplete"
    # When piped to sh, stdin carries the installer, not the setup prompts.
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

if as_root test -e "$runtime_dir"; then
    as_root mv -T -- "$runtime_dir" "$staged_dir/previous"
fi
as_root mv -T -- "$staged_dir/deneg" "$runtime_dir"

if [ "$web_update" -eq 0 ]; then
    for entrypoint in deneg deneg-bootstrap; do
        as_root ln -sfnT -- "../bundle/deneg/bin/$entrypoint" "$bin_dir/$entrypoint"
    done
    if [ "$uv_tool" != "$bin_dir/uv" ]; then
        as_root install -o root -g root -m 0755 "$uv_tool" "$bin_dir/uv"
    fi
    as_root install -o root -g root -m 0755 "$bundle/install.sh" "$bin_dir/deneg-install"
    as_root install -o root -g root -m 0644 "$bundle/deneg-update.service" "$bundle/deneg-update.path" /etc/systemd/system/
    unit_touched=1
    as_root install -o root -g root -m 0644 "$bundle/$unit" "$unit_file"
    as_root systemctl daemon-reload
fi

if [ "$autostart" -eq 0 ]; then
    enablement_touched=1
    as_root systemctl disable --now "$unit"
elif [ "$start_service" -eq 1 ]; then
    start_attempted=1
    if ! as_root systemctl start "$unit"; then
        if [ "$updating" -eq 0 ]; then
            as_root systemctl stop "$unit" || true
        fi
        fail "deneg did not start; see sudo journalctl -u deneg.service"
    fi

    if [ "$updating" -eq 0 ]; then
        as_root systemctl enable "$unit"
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
fi
if [ -n "$first_url" ]; then
    printf "Open: %s\n" "$first_url"
elif [ "$lan" -eq 1 ]; then
    (
        IFS=,
        for host in $lan_hosts; do
            printf "Open: https://%s:%s/\n" "$host" "$listen_port"
        done
    )
fi
if [ "$generated_tls" -eq 1 ]; then
    printf "Trust %s/tls-ca.crt on each client before opening this URL. Do not copy private keys.\n" "$config_dir"
fi
