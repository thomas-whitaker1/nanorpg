"""Render a story's scene graph as text a visualizer can draw.

``--check`` counts what a story contains and ``--validate`` reports what is
broken, but neither shows an author the *shape* of what they are writing. This
module emits that shape as a Graphviz ``.dot`` or Mermaid ``.mmd`` file: nodes
are scenes, edges are choices, and the styling carries the three things a link
dump cannot -- where a path is gated, where a path is one-time, and where the
story ends.

Like :mod:`nanorpg.engine.bundle`, this is an opt-in *plugin*: the CLI composes
it behind ``--graph`` and the core loader and play loop never import it. Nothing
here runs at play time, and the output is ASCII, so principles 1 and 2 are
untouched. The rendering is purely structural -- it reports the graph it was
given and knows nothing about any story.

Reachability is read from :func:`nanorpg.engine.validator.reachable_scenes`, the
engine's single static traversal, rather than re-rolled here. The state-aware
walk in :mod:`nanorpg.engine.analysis` is deliberately *not* used: it is the
expensive half of ``--check``, which already owns that analysis, and a graph
should be instant on a ninety-scene story.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Final

from nanorpg.engine.models import Choice, ContentError, Scene, Story
from nanorpg.engine.validator import reachable_scenes

__all__ = [
    "DEFAULT_FORMAT",
    "DEFAULT_LABELS",
    "GRAPH_FORMATS",
    "LABEL_MODES",
    "to_dot",
    "to_mermaid",
    "write_graph",
]

#: How much author prose survives into a node or edge label before it is elided.
#: Long enough to identify a choice, short enough that a node stays a box.
_MAX_LABEL: Final = 40

#: Node label modes: the scene id alone, or the id plus the head of its text.
#: Prose is opt-in because a graph file gets pasted places the story does not.
LABEL_MODES: Final = ("id", "text")

#: The label mode used unless the caller asks for another.
DEFAULT_LABELS: Final = "id"

#: The graph format used unless the caller asks for another.
DEFAULT_FORMAT: Final = "dot"

# How a choice's edge is drawn. A gated choice is the interesting case, so it
# wins when a choice is both gated and one-time.
_GATED: Final = "gated"
_ONCE: Final = "once"
_PLAIN: Final = "plain"


# --------------------------------------------------------------------------- #
# Shared classification (format-independent)
# --------------------------------------------------------------------------- #


def _flatten(text: str) -> str:
    """Collapse ``text`` to a single line -- content may hold tabs and newlines,
    and both formats put labels and comments on one line."""
    return " ".join(text.split())


def _truncate(text: str) -> str:
    """Flatten ``text`` to one line and cap it, eliding with ``...``."""
    flat = _flatten(text)
    if len(flat) <= _MAX_LABEL:
        return flat
    return flat[: _MAX_LABEL - 3].rstrip() + "..."


def _node_text(scene: Scene, labels: str) -> str:
    """The label for ``scene``: its id, plus the head of its text when asked.

    A pure-patch scene from an expansion can carry empty text, which would make
    the 'text' mode render a bare trailing colon; such a scene falls back to the
    id alone.
    """
    if labels == "text" and scene.text.strip():
        return f"{scene.id}: {_truncate(scene.text)}"
    return scene.id


def _edge_kind(choice: Choice) -> str:
    """Which of the three edge styles ``choice`` is drawn with."""
    if choice.gates:
        return _GATED
    if choice.once:
        return _ONCE
    return _PLAIN


# --------------------------------------------------------------------------- #
# Graphviz DOT
# --------------------------------------------------------------------------- #

_DOT_EDGE_ATTRS: Final = {_GATED: "style=dashed", _ONCE: "style=dotted", _PLAIN: ""}

_DOT_LEGEND: Final = (
    "// solid edge = free choice, dashed = gated by a condition, dotted = one-time",
    "// double outline = ending, bold = start scene, dashed node = unreachable",
)


def _dot_quote(text: str) -> str:
    """Quote ``text`` as a DOT string, escaping the two characters that bite."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _drawn(
    story: Story, part: Collection[str] | None
) -> tuple[list[str], frozenset[str]]:
    """The scenes a graph draws, in id order, and those it draws from elsewhere.

    The whole story, or ``part`` and every scene a choice in it leads to: a
    scene outside the part is drawn (so a link out shows where it goes) but
    not its own choices.
    """
    if part is None:
        return sorted(story.scenes), frozenset()
    inside = frozenset(part)
    out = {c.goto for sid in inside for c in story.scenes[sid].choices} - inside
    return sorted(inside | out), frozenset(out)


def to_dot(
    story: Story, labels: str = DEFAULT_LABELS, part: Collection[str] | None = None
) -> str:
    """Render ``story`` as a Graphviz ``digraph`` -- or only ``part`` of it.

    With ``part``, a scene outside it that a choice in it leads to is drawn
    dotted, with none of its own choices (see :func:`_drawn`). Assumes the
    graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first.
    """
    reachable = reachable_scenes(story)
    drawn, elsewhere = _drawn(story, part)
    title = _flatten(story.title)
    lines = [f"// nanorpg story graph: {_dot_quote(title)}", *_DOT_LEGEND]
    if part is not None:
        lines.append(f"// {_PART_NOTE}")
    lines.append("digraph story {")
    lines.append("  rankdir=LR;")
    lines.append(f"  label={_dot_quote(title)};")
    lines.append("  labelloc=t;")
    lines.append("  node [shape=box];")

    for scene_id in drawn:
        scene = story.scenes[scene_id]
        attrs = [f"label={_dot_quote(_node_text(scene, labels))}"]
        if not scene.choices:
            attrs.append("shape=doubleoctagon")
        if scene_id == story.start:
            attrs.append("penwidth=2")
        if scene_id in elsewhere:
            attrs.append("style=dotted")
        elif scene_id not in reachable:
            attrs.append("style=dashed")
        lines.append(f"  {_dot_quote(scene_id)} [{', '.join(attrs)}];")

    for scene_id in drawn:
        if scene_id in elsewhere:
            continue
        for choice in story.scenes[scene_id].choices:
            attrs = [f"label={_dot_quote(_truncate(choice.label))}"]
            style = _DOT_EDGE_ATTRS[_edge_kind(choice)]
            if style:
                attrs.append(style)
            lines.append(
                f"  {_dot_quote(scene_id)} -> {_dot_quote(choice.goto)} "
                f"[{', '.join(attrs)}];"
            )

    lines.append("}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Mermaid
# --------------------------------------------------------------------------- #

_MERMAID_ARROWS: Final = {_GATED: "-.->", _ONCE: "==>", _PLAIN: "-->"}

_MERMAID_LEGEND: Final = (
    "%% solid edge = free choice, dashed = gated by a condition, thick = one-time",
    "%% rounded node = ending, thick outline = start scene, dashed = unreachable",
)

#: The legend's extra line for a graph of part of a story.
_PART_NOTE: Final = "dotted node = outside the part drawn (its own choices not shown)"


def _mermaid_text(text: str) -> str:
    """Escape ``text`` for a quoted Mermaid label.

    Mermaid reads ``#`` as the start of an entity reference, so it is escaped
    first; a double quote would otherwise close the label early.
    """
    return text.replace("#", "#35;").replace('"', "#quot;")


def to_mermaid(
    story: Story, labels: str = DEFAULT_LABELS, part: Collection[str] | None = None
) -> str:
    """Render ``story`` as a Mermaid ``flowchart`` -- or only ``part`` of it
    (as :func:`to_dot` does).

    Node ids are synthetic (``n0``, ``n1``, ...) because a scene id is free-form
    printable ASCII and Mermaid's identifier grammar is not. The real id travels
    in the quoted label, where escaping makes any character safe.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first.
    """
    reachable = reachable_scenes(story)
    scene_ids, elsewhere = _drawn(story, part)
    node_of = {scene_id: f"n{index}" for index, scene_id in enumerate(scene_ids)}

    lines = [f"%% nanorpg story graph: {_flatten(story.title)}", *_MERMAID_LEGEND]
    if part is not None:
        lines.append(f"%% {_PART_NOTE}")
    lines.append("flowchart LR")

    for scene_id in scene_ids:
        scene = story.scenes[scene_id]
        label = _mermaid_text(_node_text(scene, labels))
        # A rounded "stadium" node reads as a terminus; a plain box does not.
        # (Both arms of this conditional are asserted in test_graph.py -- branch
        # coverage cannot see a conditional expression.)
        shape = f'["{label}"]' if scene.choices else f'(["{label}"])'
        lines.append(f"  {node_of[scene_id]}{shape}")

    for scene_id in scene_ids:
        if scene_id in elsewhere:
            continue
        for choice in story.scenes[scene_id].choices:
            arrow = _MERMAID_ARROWS[_edge_kind(choice)]
            label = _mermaid_text(_truncate(choice.label))
            # An empty `|""|` is not valid Mermaid, so an unlabelled choice
            # (legal content) gets a bare arrow instead. Both arms are asserted
            # in test_graph.py, for the reason noted above.
            middle = f'{arrow}|"{label}"|' if label else arrow
            lines.append(f"  {node_of[scene_id]} {middle} {node_of[choice.goto]}")

    lines.append("  classDef nanoStart stroke-width:3px;")
    lines.append("  classDef nanoUnreachable stroke-dasharray:4 4;")
    if elsewhere:
        lines.append("  classDef nanoElsewhere stroke-dasharray:1 3;")
    if story.start in node_of:
        lines.append(f"  class {node_of[story.start]} nanoStart;")
    for scene_id in scene_ids:
        if scene_id in elsewhere:
            lines.append(f"  class {node_of[scene_id]} nanoElsewhere;")
        elif scene_id not in reachable:
            lines.append(f"  class {node_of[scene_id]} nanoUnreachable;")

    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# The format registry and file output
# --------------------------------------------------------------------------- #

#: The renderers ``--graph-format`` chooses between, by name.
GRAPH_FORMATS: Final[
    Mapping[str, Callable[[Story, str, Collection[str] | None], str]]
] = {
    "dot": to_dot,
    "mermaid": to_mermaid,
}


def write_graph(
    story: Story,
    path: Path,
    *,
    fmt: str = DEFAULT_FORMAT,
    labels: str = DEFAULT_LABELS,
) -> None:
    """Render ``story`` in format ``fmt`` and write it to ``path``."""
    text = GRAPH_FORMATS[fmt](story, labels, None)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as err:
        raise ContentError(f"could not write story graph {path}: {err}") from err
