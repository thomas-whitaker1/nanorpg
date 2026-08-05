"""The tool surface, as plain functions over the engine's existing operations.

Nothing here imports the ``mcp`` SDK: every tool is an ordinary
``(...) -> dict[str, Any]`` function, so the whole surface is unit-testable
without standing up a JSON-RPC transport. :mod:`nanorpg_mcp.server` is the only
module that knows about MCP, and it does nothing but register these.

Two policies shape all of them.

**Engine error messages are passed through verbatim.** The engine already
rejects unknown keys, duplicate keys, non-ASCII and bools-as-numbers with
messages that name the offending scene, choice and field, because they were
written for a story author. That is exactly what an agent needs in order to
correct itself, so :func:`_guarded` returns ``str(err)`` unmodified -- wrapping
or rewording it would throw away the most useful thing the server has to say.

**Only :func:`scaffold_story` writes to disk.** Rendering tools return their
content as a string or a dict rather than writing a file: an authoring agent has
its own file tools, and returning content means the server never needs a policy
about clobbering the author's work. ``scaffold_story`` is safe to be the
exception because :func:`~nanorpg.engine.scaffold.write_scaffold` already refuses
an occupied path and unwinds every file it created if it fails partway.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from nanorpg.engine.analysis import DEFAULT_MAX_STATES, Finding, analyze_story
from nanorpg.engine.analysis import lint_story as _lint_story
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.graph import (
    DEFAULT_FORMAT,
    DEFAULT_LABELS,
    GRAPH_FORMATS,
    LABEL_MODES,
)
from nanorpg.engine.loader import merge_stories
from nanorpg.engine.models import ContentError, ValidationError
from nanorpg.engine.scaffold import write_scaffold
from nanorpg_mcp import stories

__all__ = [
    "TOOLS",
    "check_story",
    "export_story",
    "graph_story",
    "lint_story",
    "merge_preview",
    "scaffold_story",
    "validate_bundle",
    "validate_story",
]


def _guarded(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run ``work``, turning a content problem into a result rather than a crash.

    A malformed story is an ordinary answer for an authoring tool, not a
    protocol failure, so it comes back as ``{"ok": False, "error": ...}`` with
    the engine's own author-facing message intact.
    """
    try:
        return {"ok": True, **work()}
    except (ContentError, ValidationError) as err:
        return {"ok": False, "error": str(err)}


def _findings(findings: Sequence[Finding]) -> list[dict[str, str]]:
    """Render findings as plain records, keeping each one's severity."""
    return [{"severity": f.severity.value, "message": f.message} for f in findings]


def _overlays(overlays: list[str] | None) -> Sequence[str]:
    """Normalize an optional overlay list into something iterable."""
    return overlays or ()


def validate_story(path: str, overlays: list[str] | None = None) -> dict[str, Any]:
    """Check that a story parses and its scene graph holds together.

    Loads the story at PATH -- a story directory or a .nanostory bundle -- layers
    any OVERLAYS (expansion packs, same formats) onto it, and runs the static
    graph checks. Fatal problems (missing start scene, a choice pointing at a
    scene that does not exist, missing art) come back as one error listing every
    problem at once. Unreachable scenes are reported as non-fatal warnings.

    This is the cheapest check and the right first call after an edit.
    """

    def run() -> dict[str, Any]:
        _story, unreachable = stories.load(path, _overlays(overlays))
        return {"unreachable": unreachable}

    return _guarded(run)


def lint_story(path: str, overlays: list[str] | None = None) -> dict[str, Any]:
    """Find authoring mistakes that are silent rather than structural.

    Reports state written but never read back, a flag a condition tests that no
    effect ever sets, a var gate no effect can ever open, and art nothing
    references. Reads the story alone and never walks the state space, so it
    stays instant even on a large story -- run it freely.

    Returns findings, each with a severity of "error" or "warning".
    """

    def run() -> dict[str, Any]:
        story, _unreachable = stories.load(path, _overlays(overlays))
        return {"findings": _findings(_lint_story(story))}

    return _guarded(run)


def check_story(
    path: str,
    overlays: list[str] | None = None,
    max_states: int = DEFAULT_MAX_STATES,
) -> dict[str, Any]:
    """Walk the reachable state space and report what play can actually reach.

    The deep check: it follows conditions and effects exactly as the play loop
    would, so it catches problems that only appear once flags, inventory and vars
    are taken into account -- soft-locks, choices no reachable state can pick,
    scenes nothing can reach, and a story with no reachable ending. Includes
    everything lint_story reports.

    This is the expensive tool. MAX_STATES bounds the walk; if the walk is cut
    short, "truncated" is true and absence-based findings fall silent rather than
    claiming something is unreachable when the walk simply stopped early.
    """

    def run() -> dict[str, Any]:
        story, unreachable = stories.load(path, _overlays(overlays))
        report = analyze_story(story, max_states=max_states)
        return {
            "passes": report.ok,
            "unreachable": unreachable,
            "reachable_scenes": sorted(report.reachable_scenes),
            "endings": sorted(report.endings),
            "states_explored": report.states_explored,
            "truncated": report.truncated,
            "findings": _findings(report.findings),
        }

    return _guarded(run)


def graph_story(
    path: str,
    fmt: str = DEFAULT_FORMAT,
    labels: str = DEFAULT_LABELS,
    overlays: list[str] | None = None,
) -> dict[str, Any]:
    """Render the scene graph as text, for reasoning about branch structure.

    FMT is "dot" (Graphviz) or "mermaid". LABELS is "id" for the scene id alone
    or "text" for the id plus the start of its scene text. Styling marks the
    start scene, endings, unreachable scenes, and whether each edge is free,
    gated by a condition, or a one-shot.

    Returns the graph source as a string rather than writing a file. Rendering is
    static and does not walk the state space, so this stays fast on a large
    story -- it is the cheapest way to see the shape of a 90-scene branch.
    """

    def run() -> dict[str, Any]:
        if fmt not in GRAPH_FORMATS:
            raise ContentError(
                f"unknown graph format '{fmt}'; expected one of: "
                + ", ".join(sorted(GRAPH_FORMATS))
            )
        if labels not in LABEL_MODES:
            raise ContentError(
                f"unknown graph label mode '{labels}'; expected one of: "
                + ", ".join(LABEL_MODES)
            )
        story, _unreachable = stories.load(path, _overlays(overlays))
        return {
            "format": fmt,
            "labels": labels,
            "graph": GRAPH_FORMATS[fmt](story, labels),
        }

    return _guarded(run)


def export_story(path: str, overlays: list[str] | None = None) -> dict[str, Any]:
    """Read a whole story -- every scene, choice and art file -- as one object.

    Returns the story serialized to the versioned single-file .nanostory shape,
    which is the same data the loader parsed, in one payload. Use it to read a
    story you did not write instead of opening its files one at a time, or to
    capture the result of layering expansions.

    The returned bundle round-trips exactly: validate_bundle accepts it back.
    """

    def run() -> dict[str, Any]:
        story, _unreachable = stories.load(path, _overlays(overlays))
        return {"bundle": bundle_story(story)}

    return _guarded(run)


def validate_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Check a story you are drafting in memory, without writing any files.

    Takes a story in the single-file .nanostory shape (what export_story
    returns), parses it, and runs the same checks validate_story runs. Nothing
    touches the filesystem, so this is the way to check a draft before deciding
    where -- or whether -- to write it.
    """

    def run() -> dict[str, Any]:
        story = parse_bundle(bundle)
        return {"unreachable": stories.checked(story)}

    return _guarded(run)


def merge_preview(path: str, overlays: list[str]) -> dict[str, Any]:
    """Show what layering expansions onto a base story would produce.

    Merging is append-only: a scene an overlay introduces is added, and a scene
    that already exists is *patched* -- the overlay's choices are appended, so
    the base's choice indices and one-shot keys stay stable. Reports which scene
    ids each overlay added versus patched, and returns the merged story as a
    bundle.

    The merged result is validated, so a link between a base scene and a pack is
    checked here even though neither layer could check it alone.
    """

    def run() -> dict[str, Any]:
        merged = stories.read(path)
        added: set[str] = set()
        patched: set[str] = set()
        for overlay in overlays:
            layer = stories.read(overlay)
            for scene_id in layer.scenes:
                (patched if scene_id in merged.scenes else added).add(scene_id)
            merged = merge_stories(merged, layer)
        return {
            "added_scenes": sorted(added),
            "patched_scenes": sorted(patched),
            "unreachable": stories.checked(merged),
            "bundle": bundle_story(merged),
        }

    return _guarded(run)


def scaffold_story(path: str) -> dict[str, Any]:
    """Create a new, ready-to-play story directory at PATH.

    Writes a minimal story that already validates and checks clean -- meta.json,
    one scenes file, an empty art directory -- so you start from something that
    works rather than a blank page. Edit it from there.

    This is the only tool that writes to disk. It refuses a path that already
    holds anything, and if it fails partway it removes every file and directory
    it created, so it can never leave a half-written story behind.
    """

    def run() -> dict[str, Any]:
        target = Path(path)
        write_scaffold(target)
        return {"path": str(target)}

    return _guarded(run)


#: Every tool, in the order a server should register them. Kept here rather than
#: in ``server`` so the registration list and the functions cannot drift, and so
#: a test can assert the two agree without importing the SDK.
TOOLS: tuple[Callable[..., dict[str, Any]], ...] = (
    validate_story,
    lint_story,
    check_story,
    graph_story,
    export_story,
    validate_bundle,
    merge_preview,
    scaffold_story,
)
