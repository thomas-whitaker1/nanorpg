"""Turn a path into a :class:`~nanorpg.engine.models.Story`, and say what is wrong.

The composition here is deliberately the same one :func:`nanorpg.cli.main`
performs, so anything the CLI accepts the server accepts: both story *formats*
(a directory or a ``.nanostory`` bundle), expansions folded in **before**
validation (so a dangling link between a base scene and a pack is caught for
free), and declared addons resolved so an unknown one is reported as the content
problem it is.

Parsing (:func:`compose`) and judging (:func:`graph_problems`,
:func:`quick_problems`) are separate for the reason ``load_story`` and
``validate`` are separate in the engine: an *overlay* is not a standalone story,
and a story mid-authoring -- a scene linking to one not written yet -- is not
broken, just unfinished. The tools decide which of those they can live with.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from nanorpg.engine.analysis import lint_story
from nanorpg.engine.analysis.regions import declared_regions
from nanorpg.engine.bundle import BUNDLE_SOURCE
from nanorpg.engine.extensions import build_addons
from nanorpg.engine.loader import DIRECTORY_SOURCE, load_any, merge_stories
from nanorpg.engine.models import ContentError, Scene, Story, ValidationError
from nanorpg.engine.validator import unreachable, validate
from nanorpg_mcp.results import (
    Result,
    StoryPathError,
    StoryProblems,
    content_problems,
    finding_problems,
    problem,
)

__all__ = [
    "SOURCES",
    "compose",
    "drafted",
    "graph_problems",
    "load",
    "quick_problems",
    "read",
]

#: The story formats accepted, in the CLI's order. Bundle is checked first so a
#: ``.nanostory`` path is read as a file rather than mistaken for a directory.
SOURCES = (BUNDLE_SOURCE, DIRECTORY_SOURCE)


def read(path: Path) -> Story:
    """Parse the story at ``path`` -- no graph checks, no addon resolution.

    Raises :class:`StoryPathError` if nothing is there, and
    :class:`~nanorpg.engine.models.ContentError` if the content does not parse.
    """
    if not path.exists():
        raise StoryPathError(
            f"nothing exists at {path} (a relative path resolves against the "
            f"server's working directory, {Path.cwd()})"
        )
    return load_any(path, sources=SOURCES)


def compose(path: Path, overlays: Sequence[Path] = ()) -> Story:
    """Parse ``path`` and fold ``overlays`` onto it, without judging the result."""
    story = read(path)
    for overlay in overlays:
        story = merge_stories(story, read(overlay))
    return story


def drafted(story: Story) -> tuple[Story, list[str]]:
    """``story`` with every scene it links to but lacks stubbed as an ending.

    For work on one part of a story mid-draft: other authors' scenes may be
    missing, and nothing on this side of them depends on what lies past
    them. Returns the story and the ids stubbed (a link's ``goto`` or a
    region's exit), sorted.
    """
    scenes = dict(story.scenes)
    wanted = {c.goto for scene in story.scenes.values() for c in scene.choices}
    wanted |= {x for region in declared_regions(story).values() for x in region.exits}
    missing = sorted(wanted - set(scenes))
    for scene_id in missing:
        scenes[scene_id] = Scene(scene_id, "")
    return replace(story, scenes=scenes), missing


def graph_problems(story: Story) -> list[Result]:
    """Every problem that stops ``story`` from being played, as records.

    The validator's fatal problems (missing start, dangling ``goto``, missing
    art) and an addon declaration that does not resolve. Empty means playable.
    """
    try:
        validate(story)
    except ValidationError as err:
        return content_problems(err.problems, story)
    try:
        build_addons(story.addons)
    except ContentError as err:
        return content_problems(err.problems)
    return []


def quick_problems(story: Story) -> list[Result]:
    """The cheap whole-story check: graph problems, orphans and the lint.

    Never walks the state space, so it is instant on any story -- cheap enough
    to run after every write. The lint runs even while links are broken (it
    reads names, not paths), so a flag read but never set shows up mid-draft;
    only orphan detection needs every link to resolve, and only the lint needs
    the addons to.
    """
    problems: list[Result] = []
    try:
        validate(story)
    except ValidationError as err:
        problems += content_problems(err.problems, story)
    try:
        build_addons(story.addons)
    except ContentError as err:
        return problems + content_problems(err.problems)
    if problems:
        return problems + finding_problems(lint_story(story))
    orphans = [
        problem("warning", "unreachable-scene", f"unreachable scene '{sid}'", scene=sid)
        for sid in unreachable(story)
    ]
    for orphan in orphans:
        # Naming the start is the clue when *many* scenes are orphaned: the
        # start is usually still the starter story's, which links to none.
        orphan["fix"] = (
            f"No chain of choices from the start scene '{story.start}' leads "
            f"here: add a choice whose goto is '{orphan['scene']}' to a "
            "reachable scene, or delete it with delete_scene. If many scenes "
            "are unreachable, the start is probably wrong: set_story_info."
        )
    return orphans + finding_problems(lint_story(story))


def load(path: Path, overlays: Sequence[Path] = ()) -> Story:
    """A playable story: parsed, overlays folded in, graph sound, addons known.

    Raises :class:`StoryProblems` (records with fixes) when it is not.
    """
    story = compose(path, overlays)
    fatal = graph_problems(story)
    if fatal:
        raise StoryProblems(fatal)
    return story
