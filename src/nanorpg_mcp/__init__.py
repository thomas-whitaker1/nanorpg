"""An MCP server exposing nanorpg's authoring checks to an agent.

This package lives *outside* ``src/nanorpg`` on purpose. ``tests/test_imports.py``
AST-scans the engine package and refuses any import that is not stdlib or
intra-package, which is principle 1 ("zero runtime dependencies") made
mechanical -- so a module that imports the ``mcp`` SDK cannot live there. Keeping
the server a separate top-level package leaves that gate untouched and lets the
server use the real SDK rather than hand-rolling JSON-RPC.

The dependency arrow points one way only: this package imports the engine, and
the engine never imports this package. ``tests/test_imports.py`` asserts both
halves, because the one-way arrow is what keeps the engine's stdlib-only
guarantee meaningful.

Layout mirrors that split:

- :mod:`nanorpg_mcp.stories` -- loading and validating a story the way ``cli``
  does, so a ``.nanostory`` bundle and an expansion overlay work here too.
- :mod:`nanorpg_mcp.tools` -- one plain function per tool, no SDK import, so the
  whole surface is testable without driving a transport.
- :mod:`nanorpg_mcp.server` -- the thin shell that registers those functions and
  runs stdio. The only module that imports ``mcp``.
"""

from __future__ import annotations

from nanorpg import __version__

__all__ = ["__version__"]
