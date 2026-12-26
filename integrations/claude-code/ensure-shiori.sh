#!/bin/sh
# SessionStart hook for Claude Code: makes sure that Shiori is there.
# Installs it in cloud sessions only. On someone's own machine it just says how.
# Always ends with success and prints at most one line, because Claude reads the output.
VERSION="0.1.0"
INSTALL="curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v$VERSION/install.sh | sh"

PATH="$PATH:$HOME/.local/bin"
export PATH

is_there() {
    [ "$(shiori --version 2>/dev/null)" = "shiori $VERSION" ]
}

if is_there; then
    exit 0
fi

if [ "${CLAUDE_CODE_REMOTE:-}" = "true" ]; then
    sh -c "$INSTALL" >/dev/null 2>&1
    if is_there; then
        echo "Shiori $VERSION is installed: semantic search with 'shiori search', see 'shiori --agent-help'."
    else
        echo "Shiori $VERSION could not be installed; 'shiori search' is not available in this session."
    fi
else
    echo "This project uses Shiori $VERSION for semantic search, which is not installed here. To install it: $INSTALL"
fi
exit 0
