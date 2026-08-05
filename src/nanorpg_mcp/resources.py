"""The resource surface: reference material an agent can read *before* writing.

The tools in :mod:`nanorpg_mcp.tools` act at the correction end -- they hand back
the engine's author-facing error so an agent that wrote bad JSON is told which
scene, choice and field is wrong. This module is the prevention end. An agent
connecting to the server with no other context knows the tool names and their
argument types and nothing at all about what a scene file looks like; these
resources are where it can go and find out.

**Nothing here is a hand-written copy of the schema.** That was the whole reason
the resource half was left out of the original server: a second copy of the
reference would drift from README.md silently, and a silently-stale schema is
strictly worse than none. Every resource below is therefore *derived*:

- the reference is a slice of the README itself, which the build backend already
  ships inside the installed distribution (``readme = "README.md"`` in
  ``pyproject.toml`` puts its full text in the metadata's long description), so
  serving it needs no second file, no build step, and no restructuring of docs;
- the starter story is :data:`~nanorpg.engine.scaffold.SCAFFOLD_FILES`, the same
  literal ``--new`` writes;
- the addon list is :data:`~nanorpg.engine.extensions.ADDON_REGISTRY`, the live
  catalog ``build_addons`` resolves against.

There is exactly one copy of each fact, and these are views of it.

One consequence worth knowing: distribution metadata is a snapshot taken at
install time, so in an editable checkout a README edit is not visible here until
the package is reinstalled. What is served is the *installed* distribution's
README -- which is the one describing the engine actually running -- so this is a
development wrinkle rather than a drift in anything shipped.

Like :mod:`nanorpg_mcp.tools`, nothing here imports the ``mcp`` SDK: a resource
is a plain ``() -> str`` and :data:`RESOURCES` is the registry
:mod:`nanorpg_mcp.server` loops over, so the whole surface is testable without a
transport and a resource cannot be written and then left unregistered.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, metadata
from typing import Any, Final

from nanorpg.engine.extensions import ADDON_REGISTRY, Addon
from nanorpg.engine.scaffold import SCAFFOLD_DIRS, SCAFFOLD_FILES

__all__ = [
    "RESOURCES",
    "Resource",
    "ResourceError",
    "declarable_addons",
    "minimal_story",
    "schema_reference",
]

#: The distribution carrying the README. The engine and the server ship as one.
DISTRIBUTION: Final = "nanorpg"

#: The README heading the reference section starts at. The slice runs from here
#: to the next second-level heading, so ordinary prose edits inside the section
#: cost nothing and only a rename of the heading itself breaks it -- which the
#: tests catch loudly rather than letting the resource quietly serve nothing.
SCHEMA_HEADING: Final = "## Authoring a story"


class ResourceError(Exception):
    """A resource cannot be built -- the install, not the story, is at fault.

    Distinct from the SDK's same-named error: this one names what is missing
    from the distribution, and is what a reader of the server's log sees.
    """


def _json(data: Any) -> str:
    """Render ``data`` as the indented JSON a resource is served as."""
    return json.dumps(data, indent=2) + "\n"


def _readme() -> str:
    """The installed distribution's README, verbatim.

    Read from distribution metadata rather than from disk because that is where
    an installed package actually carries it -- there is no README beside the
    package directory in a wheel.
    """
    try:
        described = metadata(DISTRIBUTION)["Description"]
    except PackageNotFoundError as err:
        raise ResourceError(
            f"the {DISTRIBUTION} distribution is not installed, so its README "
            "is unavailable; install it (pip install -e .) to serve the schema"
        ) from err
    if described is None:
        raise ResourceError(
            f"the installed {DISTRIBUTION} distribution carries no long "
            "description, so its README is unavailable; reinstall it to serve "
            "the schema"
        )
    return described


def _section(text: str, heading: str) -> str:
    """Slice ``text`` from ``heading`` to the next second-level heading.

    A trailing horizontal rule is dropped: it separates the section from the
    next one and means nothing on its own.
    """
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        raise ResourceError(
            f"the README no longer has a {heading!r} heading, so the schema "
            "reference cannot be located in it"
        ) from None
    end = len(lines)
    for offset, line in enumerate(lines[start + 1 :], start + 1):
        if line.startswith("## "):
            end = offset
            break
    return "\n".join(lines[start:end]).strip().removesuffix("---").rstrip() + "\n"


def _summary(addon: type[Addon]) -> str:
    """``addon``'s one-line, agent-facing summary: its docstring's first line."""
    lines = (addon.__doc__ or "").strip().splitlines()
    return lines[0] if lines else addon.__name__


def schema_reference() -> str:
    """The complete story-file reference, as Markdown."""
    return _section(_readme(), SCHEMA_HEADING)


def minimal_story() -> str:
    """The starter story ``--new`` writes, as parsed JSON plus its directories."""
    return _json(
        {
            "directories": list(SCAFFOLD_DIRS),
            "files": {relative: json.loads(text) for relative, text in SCAFFOLD_FILES},
        }
    )


def declarable_addons() -> str:
    """Every addon name a story may declare in ``meta.json``, with a summary."""
    return _json(
        {
            "addons": [
                {"name": name, "summary": _summary(addon)}
                for name, addon in sorted(ADDON_REGISTRY.items())
            ]
        }
    )


@dataclass(frozen=True)
class Resource:
    """One served resource: how a client sees it, and what produces it."""

    uri: str
    name: str
    description: str
    mime_type: str
    read: Callable[[], str]


#: Every resource, in the order a server should register them. Kept here rather
#: than in ``server`` for the reason :data:`nanorpg_mcp.tools.TOOLS` is: the list
#: and the functions cannot drift, and a test can assert the two agree without
#: importing the SDK.
RESOURCES: Final[tuple[Resource, ...]] = (
    Resource(
        uri="nanorpg://schema",
        name="schema",
        description=(
            "The complete story-file reference: meta.json, the addons a story "
            "can declare, scenes, choices, the condition and effect tables with "
            "their operators, art, endings, and a worked minimal story. Read "
            "this before writing scene JSON."
        ),
        mime_type="text/markdown",
        read=schema_reference,
    ),
    Resource(
        uri="nanorpg://minimal-story",
        name="minimal-story",
        description=(
            "The starter story scaffold_story writes, as JSON: a story that "
            "already validates and checks clean, exercising an item pickup, a "
            "one-shot choice, a gated choice and two endings. A shape to copy."
        ),
        mime_type="application/json",
        read=minimal_story,
    ),
    Resource(
        uri="nanorpg://addons",
        name="addons",
        description=(
            "The addon names this engine build accepts in meta.json's addons "
            "list, each with a one-line summary of what it does. Declaring a "
            "name that is not here fails the load."
        ),
        mime_type="application/json",
        read=declarable_addons,
    ),
)
