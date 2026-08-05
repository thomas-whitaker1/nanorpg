"""Turn a path into a checked :class:`~nanorpg.engine.models.Story`.

The composition here is deliberately the same one :func:`nanorpg.cli.main`
performs, so anything the CLI accepts the server accepts: both story *formats*
(a directory or a ``.nanostory`` bundle), expansions folded in **before**
validation (so a dangling link between a base scene and a pack is caught for
free), and declared addons resolved so an unknown one is reported as the content
error it is rather than surfacing later as a crash.

:func:`read` and :func:`checked` are separate for the same reason ``load_story``
and ``validate`` are separate in the engine: an *overlay* is not a standalone
story -- it links into scenes it does not define -- so a merge preview has to
parse each layer without validating it, and validate only the merged result.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from nanorpg.engine.bundle import BUNDLE_SOURCE
from nanorpg.engine.extensions import build_addons
from nanorpg.engine.loader import DIRECTORY_SOURCE, load_any, merge_stories
from nanorpg.engine.models import Story
from nanorpg.engine.validator import validate

__all__ = ["SOURCES", "checked", "load", "read"]

#: The story formats accepted, in the CLI's order. Bundle is checked first so a
#: ``.nanostory`` path is read as a file rather than mistaken for a directory.
SOURCES = (BUNDLE_SOURCE, DIRECTORY_SOURCE)


def read(path: str) -> Story:
    """Parse the story at ``path`` -- no graph checks, no addon resolution.

    Raises :class:`~nanorpg.engine.models.ContentError` if no source recognizes
    the path or the content does not parse.
    """
    return load_any(Path(path), sources=SOURCES)


def checked(story: Story) -> list[str]:
    """Validate ``story`` and resolve its addons; return the soft warnings.

    Fatal problems (missing start, dangling ``goto``, missing art) raise
    :class:`~nanorpg.engine.models.ValidationError` with every problem listed at
    once. Unreachable scenes are non-fatal and come back as the returned list.
    Addons are resolved here, not later, so a story declaring an unknown one
    fails as a content error at load time -- as it does for the CLI.
    """
    warnings = validate(story)
    build_addons(story.addons)
    return warnings


def load(path: str, overlays: Sequence[str] = ()) -> tuple[Story, list[str]]:
    """Parse ``path``, fold in ``overlays``, then validate the merged result.

    Returns the story and its unreachable-scene warnings. Merging happens before
    validation on purpose: a link from a base scene into an expansion is only
    resolvable once both layers are present.
    """
    story = read(path)
    for overlay in overlays:
        story = merge_stories(story, read(overlay))
    return story, checked(story)
