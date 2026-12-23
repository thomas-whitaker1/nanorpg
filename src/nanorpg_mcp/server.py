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
description from the docstring, and its input schema from the annotated type
hints -- so the docstrings and ``Field`` descriptions in ``tools`` are the
agent-facing documentation. Each :class:`~nanorpg_mcp.tools.ToolSpec` adds the
behavior hints (read-only, destructive, idempotent) a client shows.
"""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from nanorpg import __version__
from nanorpg_mcp import resources, tools

__all__ = ["INSTRUCTIONS", "build_server", "main"]

INSTRUCTIONS = """\
Tools for writing nanorpg stories: choose-your-own-adventure games made of
scenes (text plus numbered choices) that link to each other by scene id.

Workflow:
1. new_story creates a working starter story (or open an existing one with
   story_overview).
2. write_scene adds or replaces one scene; write_scenes writes several that
   link to each other in one call. Choices link scenes by id; linking to a
   scene you have not written yet is fine -- the answer lists it under
   next_steps.
3. check_story after edits ('quick'); before finishing, check_story with
   depth='full', then play_path to read a route the way a player would.

Every answer has ok, problems (each with a fix) and next_steps -- follow them.
ok means the call worked; what is wrong with the story is under problems.
Expansion packs: write with path=the pack and base=the story it extends; check
and play with path=the story and overlays=[the pack].
get_reference(topic) explains any part of the format; start with 'overview'.
To make a scene react to earlier choices without copying it, give it
'paragraphs' (text shown only while a condition holds); for a word that
changes with state, like how people address the player, declare a term with
set_story_info(terms=...) and write {name} in the text.
All text must be printable ASCII: write -- for a dash and plain " quotes.
A large story ('regions' check mode, several authors): pass prefix and/or
files to story_overview and check_story to see only your part; check one
region with check_story(region=...); play_path(to=scene) plays to any scene,
and play_path(from_region=entry) plays a region from one of its arrival
states while the scenes before it are being rewritten; write_scene with
labels fills in a stub's choices without retyping them;
save_witness and repair_witnesses keep the recorded proof routes working;
generate_witnesses finds the routes a full check could not confirm.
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
    for spec in tools.TOOLS:
        server.tool(
            title=spec.title,
            annotations=ToolAnnotations(
                title=spec.title,
                read_only_hint=spec.read_only,
                destructive_hint=spec.destructive,
                idempotent_hint=spec.idempotent,
                open_world_hint=False,
            ),
        )(spec.fn)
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
