"""The MCP shell: register the tools and resources, and serve them over stdio.

This is the only module in the repository that imports the ``mcp`` SDK, and it
holds no authoring logic -- every tool body lives in :mod:`nanorpg_mcp.tools` and
every resource in :mod:`nanorpg_mcp.resources`, both as plain functions. Keeping
the split that sharp means the SDK is swappable and both surfaces stay testable
without a transport.

Registration is a loop over :data:`~nanorpg_mcp.tools.TOOLS` and
:data:`~nanorpg_mcp.resources.RESOURCES` rather than a stack of decorators, so
neither a tool nor a resource can be written and then silently left
unregistered. The SDK derives each tool's name from the function, its
description from the docstring, and its input schema from the type hints -- so
the docstrings in ``tools`` are the agent-facing documentation, not just
developer notes. A resource carries its own metadata instead, because what a
client shows for it is a description of the *content*, not of a call.

The two halves answer opposite ends of the same problem: the tools tell an agent
what is wrong with what it wrote, the resources tell it what to write in the
first place.
"""

from __future__ import annotations

from mcp.server import MCPServer

from nanorpg import __version__
from nanorpg_mcp import resources, tools

__all__ = ["build_server", "main"]

INSTRUCTIONS = """\
Authoring tools for nanorpg, a stdlib-only choose-your-own-adventure engine.

A story is a directory holding meta.json (title and start scene), scenes/*.json,
and art/*.txt -- or a single .nanostory bundle file. Every tool accepts either
form wherever it takes a path, and most accept a list of expansion overlays to
layer on first.

Before writing scene JSON, read the nanorpg://schema resource -- it is the whole
field reference, and nanorpg://minimal-story is a working story to shape yours
after. nanorpg://addons lists the addon names meta.json accepts.

Write scene files with your own file tools; use these to check what you wrote.
After an edit, validate_story is the cheap first check and lint_story catches
silent mistakes; reach for check_story when you need to know what play can
actually reach, and graph_story to see the branch structure. Only scaffold_story
writes to disk.

Errors come back as {"ok": false, "error": ...} carrying the engine's own
message, which names the offending scene, choice and field -- read it literally,
it is written to be acted on.
"""


def build_server() -> MCPServer:
    """Build the server with every registered tool and resource.

    Both registries are looped over rather than decorated one by one, so the
    served surface is exactly :data:`nanorpg_mcp.tools.TOOLS` and
    :data:`nanorpg_mcp.resources.RESOURCES`.
    """
    server = MCPServer(
        name="nanorpg",
        title="nanorpg story authoring",
        version=__version__,
        instructions=INSTRUCTIONS,
    )
    for tool in tools.TOOLS:
        server.tool()(tool)
    for resource in resources.RESOURCES:
        server.resource(
            resource.uri,
            name=resource.name,
            description=resource.description,
            mime_type=resource.mime_type,
        )(resource.read)
    return server


def main() -> None:
    """Console entry point: serve the authoring tools over stdio."""
    build_server().run(transport="stdio")
