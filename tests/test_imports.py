"""Guard the core promise: the engine imports only the standard library.

Scans every import statement in every module of the ``nanorpg`` package and
asserts each top-level module is either the stdlib or ``nanorpg`` itself.

**The scan boundary is a decision, not an accident.** The scanned root is the
play-time package and nothing else: ``src/nanorpg_mcp`` (the opt-in MCP
authoring server) sits *beside* it and does import a third-party SDK, which is
the whole reason it lives outside. Principle 1 is about what ``import nanorpg``
drags in at play time, so a separate package that depends on the engine costs the
promise nothing -- but only while the dependency arrow points one way. The two
tests at the bottom pin both halves: the server is outside the scanned tree, and
no engine module reaches back into it. Widening ``_ALLOWED`` to admit
``nanorpg_mcp`` would quietly undo that, which is why it is asserted rather than
left to the naming.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import nanorpg
import nanorpg_mcp

_ALLOWED = {"nanorpg", "__future__"}


def _imported_top_levels(source: str) -> set[str]:
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        # Relative imports (level > 0) are intra-package; skip them.
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_engine_imports_stdlib_only() -> None:
    package_dir = Path(nanorpg.__file__).parent
    stdlib = sys.stdlib_module_names

    offenders: dict[str, set[str]] = {}
    for path in sorted(package_dir.rglob("*.py")):
        third_party = {
            name
            for name in _imported_top_levels(path.read_text(encoding="utf-8"))
            if name not in _ALLOWED and name not in stdlib
        }
        if third_party:
            offenders[path.name] = third_party

    assert not offenders, f"non-stdlib imports found: {offenders}"


def test_the_scan_covers_the_play_time_package_and_stops_there() -> None:
    # The server is a sibling of the engine, not a child of it, so it is outside
    # the scan by construction rather than by an exemption someone could relax.
    engine_dir = Path(nanorpg.__file__).parent
    server_dir = Path(nanorpg_mcp.__file__).parent

    assert engine_dir.name == "nanorpg"
    assert server_dir.name == "nanorpg_mcp"
    assert server_dir.parent == engine_dir.parent
    assert not server_dir.is_relative_to(engine_dir)


def test_the_engine_never_imports_the_mcp_server() -> None:
    # The one-way arrow is what keeps the stdlib-only promise meaningful: the
    # server may depend on the engine, never the reverse. Without this, an engine
    # module could reach the `mcp` SDK transitively while the scan above -- which
    # only sees `nanorpg_mcp`, a name it would have to be told to allow -- stayed
    # green if that name were ever added to `_ALLOWED`.
    package_dir = Path(nanorpg.__file__).parent

    importers = [
        path.name
        for path in sorted(package_dir.rglob("*.py"))
        if "nanorpg_mcp" in _imported_top_levels(path.read_text(encoding="utf-8"))
    ]

    assert not importers, f"engine modules importing the MCP server: {importers}"


def test_the_boundary_guard_actually_catches_a_reach_back() -> None:
    # Without this, a scan that silently matched nothing would still pass -- the
    # same reason test_ascii_output.py guards its own guard.
    assert "nanorpg_mcp" in _imported_top_levels("import nanorpg_mcp")
    assert "nanorpg_mcp" in _imported_top_levels("from nanorpg_mcp import tools")
    assert "nanorpg_mcp" in _imported_top_levels("import nanorpg_mcp.server as s")
    # ...and that it does not fire on the engine's own intra-package imports.
    assert "nanorpg_mcp" not in _imported_top_levels("from nanorpg.engine import game")
