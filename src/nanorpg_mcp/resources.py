"""The resource surface: reference material an agent can read *before* writing.

The tools in :mod:`nanorpg_mcp.tools` act at the correction end -- they hand back
the engine's author-facing error so an agent that wrote bad JSON is told which
scene, choice and field is wrong. This module is the prevention end. An agent
connecting to the server with no other context knows the tool names and their
argument types and nothing at all about what a scene file looks like; these
resources are where it can go and find out.

**Nothing here is a hand-written copy of the schema.** That was the whole reason
the resource half was left out of the original server: a second copy of the
reference would drift from the docs silently, and a silently-stale schema is
strictly worse than none. Every resource below is therefore *derived*:

- the format reference is ``docs/STORY_FORMAT.md`` and the craft guide is
  ``docs/AUTHORING.md``, themselves: the build copies both into the wheel
  (``_build_hooks.py``), and a source checkout reads them from ``docs/``;
- the starter story is :data:`~nanorpg.engine.scaffold.SCAFFOLD_FILES`, the same
  literal ``--new`` writes;
- the addon list is :data:`~nanorpg.engine.extensions.ADDON_REGISTRY`, the live
  catalog ``build_addons`` resolves against.

The same sources are also served a section at a time, by topic name, through
:func:`reference` (the ``get_reference`` tool). A tool reaches clients that
never read resources, and one section is a payload a small model can afford in
the middle of writing -- which is when it needs it.

There is exactly one copy of each fact, and these are views of it.

Like :mod:`nanorpg_mcp.tools`, nothing here imports the ``mcp`` SDK: a resource
is a plain ``() -> str`` and :data:`RESOURCES` is the registry
:mod:`nanorpg_mcp.server` loops over, so the whole surface is testable without a
transport and a resource cannot be written and then left unregistered.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources as package_files
from pathlib import Path
from typing import Any, Final, Literal

from nanorpg.engine.extensions import ADDON_REGISTRY, Addon
from nanorpg.engine.scaffold import SCAFFOLD_DIRS, SCAFFOLD_FILES

__all__ = [
    "RESOURCES",
    "TOPICS",
    "Resource",
    "ResourceError",
    "Topic",
    "TopicName",
    "declarable_addons",
    "guide_text",
    "minimal_story",
    "reference",
    "schema_reference",
]


class ResourceError(Exception):
    """A resource cannot be built -- the install, not the story, is at fault.

    Distinct from the SDK's same-named error: this one names what is missing
    from the distribution, and is what a reader of the server's log sees.
    """


def _json(data: Any) -> str:
    """Render ``data`` as the indented JSON a resource is served as."""
    return json.dumps(data, indent=2) + "\n"


def _section(text: str, heading: str) -> str:
    """Slice ``text`` from ``heading`` to the next heading of its level or above.

    ``## X`` runs to the next ``## `` (or ``# ``); ``### X`` also stops at the
    next ``### ``. Lines inside fenced code blocks are never taken for headings.
    A trailing horizontal rule is dropped: it separates the section from the
    next one and means nothing on its own.
    """
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        raise ResourceError(
            f"the document no longer has a {heading!r} heading, so that section "
            "cannot be located in it"
        ) from None
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    fenced = False
    for offset, line in enumerate(lines[start + 1 :], start + 1):
        if line.startswith("```"):
            fenced = not fenced
            continue
        depth = len(line) - len(line.lstrip("#"))
        if not fenced and 0 < depth <= level and line[depth : depth + 1] == " ":
            end = offset
            break
    return "\n".join(lines[start:end]).strip().removesuffix("---").rstrip() + "\n"


#: The documents' file names, in the built package and in ``docs/``.
FORMAT_FILE: Final = "STORY_FORMAT.md"
GUIDE_FILE: Final = "AUTHORING.md"


def _document(name: str) -> str:
    """A document from ``docs/``: the copy built into the package, else the
    checkout's.

    A wheel carries the documents inside ``nanorpg_mcp`` (copied at build time
    by ``_build_hooks.py``). An editable install maps the package onto ``src/``,
    where no copy is made, so it reads ``docs/`` directly.
    """
    packaged = package_files.files("nanorpg_mcp").joinpath(name)
    if packaged.is_file():
        return packaged.read_text(encoding="utf-8")
    checkout = Path(__file__).resolve().parents[2] / "docs" / name
    if checkout.is_file():
        return checkout.read_text(encoding="utf-8")
    raise ResourceError(
        f"{name} is not in this install; reinstall nanorpg from a wheel or a "
        "source checkout to serve it"
    )


def guide_text() -> str:
    """The author's craft guide, as Markdown."""
    return _document(GUIDE_FILE)


def _summary(addon: type[Addon]) -> str:
    """``addon``'s one-line, agent-facing summary: its docstring's first line."""
    lines = (addon.__doc__ or "").strip().splitlines()
    return lines[0] if lines else addon.__name__


def schema_reference() -> str:
    """The complete story-file reference, as Markdown."""
    return _document(FORMAT_FILE)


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


# --------------------------------------------------------------------------- #
# Topics: the same sources, one section at a time
# --------------------------------------------------------------------------- #

#: Every topic ``get_reference`` serves. Spelled out as a ``Literal`` so the
#: tool's schema offers them as an enum; a test keeps it equal to ``TOPICS``.
TopicName = Literal[
    "overview",
    "meta",
    "addons",
    "terms",
    "scenes",
    "paragraphs",
    "choices",
    "conditions",
    "effects",
    "state",
    "art",
    "endings",
    "example",
    "workflow",
    "beats",
    "branching",
    "state-design",
    "gating",
    "ending-design",
    "check-cost",
    "regions",
    "prose",
    "expansions",
    "checklist",
]


@dataclass(frozen=True)
class Topic:
    """One reference topic: where its text comes from, and what it covers."""

    summary: str
    read: Callable[[], str]


def _format_topic(heading: str, summary: str) -> Topic:
    return Topic(summary, lambda: _section(schema_reference(), heading))


def _guide_topic(heading: str, summary: str) -> Topic:
    return Topic(summary, lambda: _section(guide_text(), heading))


def _overview() -> str:
    """The index: what a story is, how to work, and every topic by name."""
    lines = [
        "# nanorpg reference",
        "",
        "A story is a folder: meta.json (title, start scene id, addons), "
        "scenes/*.json (each file maps scene id -> scene) and art/*.txt "
        "(optional ASCII pictures). A scene has text and choices; each choice "
        "has a label and a goto naming another scene id. A choice can be gated "
        "by a condition ('if') and change state when taken ('effect'). A scene "
        "with no choices is an ending. A flag, item or var starts unset (a "
        "var reads 0) unless meta.json's 'initial' block gives it a starting "
        "value (set_story_info's initial argument). A word that changes with "
        "state, written {name} in text, is a term declared in meta.json "
        "(set_story_info's terms argument). All text must be printable ASCII.",
        "",
        "Topics (call get_reference with one of these names):",
        "",
    ]
    lines.extend(
        f"- {name}: {topic.summary}"
        for name, topic in TOPICS.items()
        if name != "overview"
    )
    return "\n".join(lines) + "\n"


#: Topic name -> where its text comes from. The schema topics slice the
#: story format; the craft topics slice the guide.
TOPICS: Final[dict[str, Topic]] = {
    "overview": Topic("What a story is, and the list of topics.", _overview),
    "meta": _format_topic(
        "## `meta.json`", "meta.json: title, start scene, and enabled addons."
    ),
    "addons": Topic(
        "The addon names this build accepts, with what each does.",
        lambda: declarable_addons(),
    ),
    "terms": _format_topic(
        "## Terms (`terms` in `meta.json`)",
        "Words in text that depend on state, like {title}, declared in meta.json.",
    ),
    "scenes": _format_topic(
        "## Scenes (`scenes/*.json`)",
        "A scene's fields: text, paragraphs, art, choices.",
    ),
    "paragraphs": _format_topic(
        "## Paragraphs (`paragraphs`)",
        "Scene text shown only while a condition holds (an NPC who remembers).",
    ),
    "choices": _format_topic(
        "## Choices", "A choice's fields: label, goto, if, when, effect, once, locked."
    ),
    "conditions": _format_topic(
        "## Conditions (`if`)", "Gating a choice: flags, items, var comparisons."
    ),
    "effects": _format_topic(
        "## Effects (`effect`)", "Changing state: set flags, add items, inc vars."
    ),
    "state": _format_topic(
        "## Player state", "What the engine tracks: flags, items, vars, once."
    ),
    "art": _format_topic("## Art", "ASCII art files and how a scene shows one."),
    "endings": _format_topic(
        "## Endings & validation", "What makes an ending; what the checks find."
    ),
    "example": _format_topic(
        "## A complete minimal story", "A whole small story to copy the shape of."
    ),
    "workflow": _guide_topic(
        "## The loop you will actually work in",
        "Craft: the write-check-play loop.",
    ),
    "beats": _guide_topic(
        "## Scenes are beats, not rooms", "Craft: what one scene should hold."
    ),
    "branching": _guide_topic(
        "## Four branching shapes",
        "Craft: corridor, mirror-pair, hub, true fork -- branching without "
        "exploding the story.",
    ),
    "state-design": _guide_topic(
        "## Choosing your state", "Craft: when to use a flag, an item, or a var."
    ),
    "gating": _guide_topic(
        "## Gating: hidden, or teased", "Craft: hide a gated choice or show it locked."
    ),
    "ending-design": _guide_topic(
        "## Designing endings", "Craft: ending ladders and earned endings."
    ),
    "check-cost": _guide_topic(
        "## What your story costs `--check`",
        "Craft: keeping the full check fast.",
    ),
    "regions": _guide_topic(
        "### Checking a large story",
        "Craft: a story too large to check whole -- regions, witnesses and a "
        "skeleton to check against.",
    ),
    "prose": _guide_topic("## Prose and art", "Craft: writing text and art."),
    "expansions": _guide_topic(
        "## Writing an expansion", "Craft: layering new content onto a story."
    ),
    "checklist": _guide_topic(
        "## Before you ship", "Craft: the last checks before a story is done."
    ),
}


def reference(topic: str) -> str:
    """The text of reference ``topic`` (a key of :data:`TOPICS`)."""
    return TOPICS[topic].read()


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
            "The starter story new_story writes, as JSON: a story that "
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
    Resource(
        uri="nanorpg://guide",
        name="guide",
        description=(
            "The author's craft guide: branching shapes, choosing state, "
            "gating, designing endings, keeping the full check fast, and a "
            "pre-ship checklist. get_reference serves it a section at a time."
        ),
        mime_type="text/markdown",
        read=guide_text,
    ),
)
