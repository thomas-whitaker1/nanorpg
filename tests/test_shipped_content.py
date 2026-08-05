"""Every story and expansion this repo ships stays loadable, valid, and sound.

The engine's own correctness is proved elsewhere against inline fixtures; this
module is the standing guard on the *content* -- the blind spot the line-coverage
gate cannot see, since stories are data rather than ``src/``. It is deliberately
data-driven: cases are discovered from the filesystem, so a story or expansion
added later is covered the moment it is dropped in, and nothing here pins a
scene count, title, or ending name that an author would then have to come back
and edit. That is the "drop a directory" guarantee extended to the test suite.

It doubles as the only exercise of the analysis walk's state-space folds at real
scale -- a 90-scene story, and merges near 80 -- where a truncated walk would
actually show up, rather than the handful of scenes an inline fixture carries.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from nanorpg.engine.analysis import analyze_story, format_report
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import Story
from nanorpg.engine.validator import validate

_CONTENT = Path(str(resources.files("nanorpg").joinpath("content")))
# Expansions are repo examples rather than package data; they live beside src/.
_EXPANSIONS = Path(__file__).resolve().parents[1] / "expansions"

_STORY_DIRS = sorted(p for p in _CONTENT.iterdir() if p.is_dir())
_EXPANSION_DIRS = sorted(p for p in _EXPANSIONS.iterdir() if p.is_dir())


def _assert_sound(story: Story) -> None:
    # Dangling gotos and missing art raise out of validate; unreachable scenes
    # come back as warnings, so an empty list is the whole static bill of health.
    assert validate(story) == []
    assert story.start in story.scenes

    report = analyze_story(story)
    # Truncation first: the absence-findings fall silent on an incomplete walk,
    # so a report that stopped early would make `ok` vacuous rather than earned.
    assert not report.truncated, format_report(report)
    # Not merely `ok` (which allows warnings): shipped content lints clean too,
    # so a flag set and never read, or a gate nothing can open, fails here
    # rather than sitting in the flagship stories teaching the wrong thing.
    assert report.findings == (), format_report(report)
    assert report.endings  # a story you cannot finish is not shippable


@pytest.mark.parametrize("path", _STORY_DIRS, ids=lambda p: p.name)
def test_bundled_story_is_sound(path: Path) -> None:
    _assert_sound(load_story(path))


@pytest.mark.parametrize("path", _EXPANSION_DIRS, ids=lambda p: p.name)
def test_expansion_merged_onto_its_base_is_sound(path: Path) -> None:
    # Packs are named `<base>-<pack>`, so the base a pack targets is read off its
    # directory name; a pack that breaks the convention fails loudly here rather
    # than being silently skipped.
    base_name = path.name.split("-", 1)[0]
    base_path = _CONTENT / base_name
    assert base_path.is_dir(), f"expansion '{path.name}' names no bundled base story"

    # Folded exactly as the CLI folds --with, so a link that dangles only across
    # the base/pack seam is caught here too.
    _assert_sound(merge_stories(load_story(base_path), load_story(path)))
