#!/usr/bin/env bash
# Play "The Olive Crown" (olympiad) with every available expansion layered on.
#
# One command, no arguments needed:
#     ./play-olympiad.sh
#
# Any extra arguments are passed through to nanorpg, e.g.
#     ./play-olympiad.sh --no-color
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

# Auto-discover every olympiad expansion so new ones are picked up for free.
with_args=()
for exp in "$root"/expansions/olympiad-*/; do
    [ -d "$exp" ] || continue
    with_args+=(--with "${exp%/}")
done

exec "$python" -m nanorpg --story olympiad "${with_args[@]}" "$@"
