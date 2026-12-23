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

A story that declares ``"check": "regions"`` is checked the way ``--check``
checks it -- without a whole walk -- and must then also have every region
proven and every scene confirmed reachable by a replayed route (an
unconfirmed one is a finding, so it fails here). Routes the checker cannot
find itself live beside the story, in the ``witnesses.json`` a plain ``--check``
reads. A story with a frozen contract
under ``tests/contracts/<story>/`` must match it exactly, as ``--check
--against`` would say, so an edit cannot quietly change a contract row.
``tests/fixtures/stories/`` holds stories that exercise the pipeline without
shipping.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from benchmarks.regiongen import referee
from nanorpg.engine.analysis import analyze_story, format_report
from nanorpg.engine.analysis.contracts import as_contract, compare_contracts, rows
from nanorpg.engine.loader import discover_stories, load_story, merge_stories
from nanorpg.engine.models import Story
from nanorpg.engine.validator import reachable_scenes, validate
from nanorpg.engine.witness import read_witnesses, story_witnesses

_CONTENT = Path(str(resources.files("nanorpg").joinpath("content")))
# Expansions are repo examples rather than package data; they live beside src/.
_EXPANSIONS = Path(__file__).resolve().parents[1] / "expansions"

_TESTS = Path(__file__).resolve().parent
_CONTRACTS = _TESTS / "contracts"

_STORY_DIRS = sorted(p for p in _CONTENT.iterdir() if p.is_dir())
_EXPANSION_DIRS = sorted(p for p in _EXPANSIONS.iterdir() if p.is_dir())
_FIXTURE_DIRS = sorted(p for p in (_TESTS / "fixtures" / "stories").iterdir())
_CONTRACT_DIRS = sorted(p for p in _CONTRACTS.iterdir() if p.is_dir())


def _witnesses(path: Path) -> list[tuple[str, tuple[int, ...]]]:
    """The witness routes shipped beside the story at ``path``, if any."""
    return [
        (w.label, w.route)
        for source in story_witnesses(path)
        for w in read_witnesses(source)
    ]


def _assert_sound(story: Story, path: Path) -> None:
    # Dangling gotos and missing art raise out of validate; unreachable scenes
    # come back as warnings, so an empty list is the whole static bill of health.
    assert validate(story) == []
    assert story.start in story.scenes

    report = analyze_story(story, witnesses=_witnesses(path))
    # Truncation first: the absence-findings fall silent on an incomplete walk,
    # so a report that stopped early would make `ok` vacuous rather than earned.
    assert not report.truncated, format_report(report)
    # Not merely `ok` (which allows warnings): shipped content lints clean too,
    # so a flag set and never read, or a gate nothing can open, fails here
    # rather than sitting in the flagship stories teaching the wrong thing.
    assert report.findings == (), format_report(report)
    assert report.endings  # a story you cannot finish is not shippable
    if report.mode == "regions":
        # "No findings" must not be vacuous: every region proven, every
        # scene confirmed by a replayed route.
        assert all(r.proven for r in report.regions), format_report(report)
        assert report.reachable_scenes == reachable_scenes(story)


@pytest.mark.parametrize("path", _STORY_DIRS, ids=lambda p: p.name)
def test_bundled_story_is_sound(path: Path) -> None:
    _assert_sound(load_story(path), path)


@pytest.mark.parametrize("path", _FIXTURE_DIRS, ids=lambda p: p.name)
def test_fixture_story_is_sound(path: Path) -> None:
    story = load_story(path)
    _assert_sound(story, path)
    # Small enough to walk whole, so the whole walk referees the regions.
    verdict = referee(story)
    assert verdict is not None
    assert verdict.misses() == []


@pytest.mark.parametrize("path", _CONTRACT_DIRS, ids=lambda p: p.name)
def test_bundled_story_matches_its_frozen_contract(path: Path) -> None:
    # A contract is named for the bundled story it freezes; one that names no
    # story fails here rather than guarding nothing.
    story_path = _CONTENT / path.name
    assert story_path.is_dir(), f"contract '{path.name}' names no bundled story"
    skeleton = as_contract(load_story(path))
    assert validate(skeleton) == []
    assert rows(skeleton)  # a contract with no rows would compare nothing
    findings = compare_contracts(load_story(story_path), skeleton)
    assert findings == [], "\n".join(f.message for f in findings)


def test_the_launcher_leads_with_a_chosen_story() -> None:
    # The first story a player is offered is picked on purpose (meta.json
    # "order"), and no two bundled stories claim the same place.
    orders = [load_story(p).order for p in discover_stories()]
    assert orders[0] is not None
    declared = [order for order in orders if order is not None]
    assert len(declared) == len(set(declared))


def test_a_fixture_exercises_regions_and_witnesses() -> None:
    # Guard the guard: at least one fixture runs the compositional pipeline,
    # with witnesses that the engine accepts.
    stories = {p.name: load_story(p) for p in _FIXTURE_DIRS}
    regions = [n for n, s in stories.items() if s.check == "regions"]
    assert regions
    assert any(_witnesses(p) for p in _FIXTURE_DIRS if p.name in regions)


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
    merged = merge_stories(load_story(base_path), load_story(path))
    _assert_sound(merged, base_path)
