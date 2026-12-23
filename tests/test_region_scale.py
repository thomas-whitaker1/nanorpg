"""Regions mode at scale (design 10.4).

``benchmarks/kingdomgen.py`` builds a long story of many ventures:
eras of seasons, each a hub of ventures, each venture a region -- 1,000
scenes and 250 regions, with far too much state to walk whole. The only test
that would notice the cost going quadratic, so its time bounds are loose (CI
machines vary) but finite. The witness search, which walks a slice of the
whole story per target, is held to a smaller one: its cost grows with
how deep the targets lie (``python -m benchmarks.kingdomgen`` times it at
full size).
"""

from __future__ import annotations

import time

from benchmarks.kingdomgen import generate_kingdom
from benchmarks.regiongen import referee
from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.analysis.region_walk import check_regions
from nanorpg.engine.validator import reachable_scenes, validate


def test_two_hundred_and_fifty_regions_are_proved_quickly() -> None:
    story = generate_kingdom(eras=5, ventures=50)
    validate(story)
    assert len(story.scenes) > 1_000
    began = time.perf_counter()
    results, statics, walked = check_regions(story)
    took = time.perf_counter() - began
    assert len(results) == 250
    assert all(r.proven for r in results)
    assert statics == walked == ()
    assert took < 30, f"250 regions took {took:.1f} s"


def test_a_kingdom_is_confirmed_whole_without_a_whole_walk() -> None:
    story = generate_kingdom(eras=2, ventures=25)
    began = time.perf_counter()
    report = analyze_story(story)
    took = time.perf_counter() - began
    assert report.findings == ()
    assert all(r.proven for r in report.regions)
    # Each climax relies on its region; every hub is total on its own.
    assert report.scenes_by_region == 50
    assert report.scenes_not_total == 0
    # Every scene and both endings are confirmed by replayed routes.
    assert report.reachable_scenes == reachable_scenes(story)
    assert report.endings == {"end_crowned", "end_abdicated"}
    assert took < 60, f"a 50-region kingdom took {took:.1f} s"


def test_a_small_kingdom_agrees_with_its_whole_walk() -> None:
    verdict = referee(generate_kingdom(eras=2, ventures=4, bonds=3), 400_000)
    assert verdict is not None
    assert verdict.misses() == []
    assert verdict.locks == verdict.flagged == set()
