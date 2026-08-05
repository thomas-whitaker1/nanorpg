#!/usr/bin/env bash
# Play "The Closed Room" (convention) -- the 1787 Constitutional Convention.
#
# One command, no arguments needed:
#     ./play-convention.sh
#
# Any extra arguments are passed through to nanorpg, e.g.
#     ./play-convention.sh --no-color
set -euo pipefail

# Resolve the repo root (this script's directory) so it works from anywhere.
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"

# Prefer the project virtualenv if one exists; fall back to python3 with src on
# the path (the engine is stdlib-only, so no install is required to play).
if [ -x "$root/.venv/bin/python" ]; then
    python="$root/.venv/bin/python"
elif [ -x "$root/.venv/Scripts/python.exe" ]; then
    python="$root/.venv/Scripts/python.exe"
else
    python="python3"
    export PYTHONPATH="$root/src${PYTHONPATH:+:$PYTHONPATH}"
fi

exec "$python" -m nanorpg --story convention "$@"
