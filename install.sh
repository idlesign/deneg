#!/bin/sh
set -eu

app="deneg"

install_uma() (
    installer=$(mktemp)
    trap 'rm -f -- "$installer"' EXIT
    trap 'exit 1' HUP INT TERM
    curl -qfsSL --proto "=https" --proto-redir "=https" -o "$installer" \
        https://github.com/idlesign/upmyapp/releases/latest/download/install.sh
    sh "$installer"
)

install_app() {
    case "${1-}" in
        -h|--help)
            printf "Usage: install.sh\nInstall UMA if needed, then install or update %s.\n" "$app"
            exit 0
            ;;
    esac
    if [ "$#" -ne 0 ]; then
        printf "install.sh: unsupported arguments; run install.sh --help\n" >&2
        exit 1
    fi

    target="pypi:$app"
    if [ -e "/opt/$app" ]; then
        target="$app"
    fi

    # With curl | sh, UMA still needs the terminal for approval and account setup.
    if [ ! -t 0 ]; then
        exec </dev/tty
    fi

    PATH="$PATH:/usr/local/bin"
    if ! command -v uma >/dev/null; then
        install_uma
    fi
    exec uma up "$target"
}

install_app "$@"
