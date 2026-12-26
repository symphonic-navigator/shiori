#!/bin/sh
# Installs Shiori with uv, and uv itself if it is missing.
# https://github.com/symphonic-navigator/shiori
set -u

VERSION="v0.1.0"
SOURCE="git+https://github.com/symphonic-navigator/shiori@$VERSION"

fail() {
    echo "Shiori $VERSION was not installed: $1" >&2
    exit 1
}

PATH="$PATH:${XDG_BIN_HOME:-$HOME/.local/bin}"
export PATH

if ! command -v uv >/dev/null 2>&1; then
    echo "Installing uv, which installs and runs Shiori"
    installer=$(curl -LsSf https://astral.sh/uv/install.sh) || fail "uv could not be downloaded from astral.sh"
    printf '%s\n' "$installer" | sh || fail "the installer of uv failed"
    command -v uv >/dev/null 2>&1 || fail "uv is not on the PATH after its installation"
fi

uv tool install --force "$SOURCE" || fail "'uv tool install $SOURCE' failed"
command -v shiori >/dev/null 2>&1 || fail "'shiori' is not on the PATH; run 'uv tool update-shell'"
echo "Installed $(shiori --version). Next: shiori doctor"
