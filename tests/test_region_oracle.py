"""The differential oracle: regions mode against the whole walk (design 10.1).

Random stories small enough to walk whole get random regions
(``benchmarks/regiongen.py``: reads filled with what is live at the entry,
regions failing their statics dropped), and the compositional check is
refereed against the whole walk:

- **no missed soft-lock**: every scene the whole walk strands the player in is
  flagged by the lint (outside regions) or by every proven region holding it;
- **dead means dead**: every scene or choice a region walk calls dead is one
  the whole walk never reaches or offers.

Over-reports are allowed (they are the price of not walking whole); their
rate is printed by ``python -m benchmarks.regiongen``.
"""

from __future__ import annotations

import copy
import random
from collections import Counter
from dataclasses import replace

import pytest

from benchmarks.densegen import generate_dense
from benchmarks.fuzzgen import FAMILIES, settle
from benchmarks.fuzzgen import engine_walk as fuzz_engine
from benchmarks.fuzzgen import referee as referee_fuzz
from benchmarks.regiongen import (
    Verdict,
    referee,
    with_groups,
    with_regions,
)
from benchmarks.storygen import Knobs, generate
from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.analysis.regions import _steps, _thresholds, live_at_entry, members
from nanorpg.engine.models import Region, Story


def _sampled(seed: int) -> Knobs:
    rng = random.Random(seed)
    return Knobs(
        seed=seed,
        chapters=rng.randint(1, 2),
        sides=rng.randint(1, 4),
        flags=rng.randint(0, 3),
        memory=rng.randint(0, 2),
        rising=rng.randint(0, 2),
        falling=rng.randint(0, 1),
        once=rng.randint(0, 3),
        counts=rng.randint(0, 2),
        items=rng.randint(0, 2),
        wander=rng.random() < 0.7,
    )


def _sound(story: Story) -> Verdict | None:
    verdict = referee(story)
    if verdict is not None:
        assert verdict.misses() == []
    return verdict


@pytest.mark.parametrize("seed", range(40))
def test_chaptered_stories_lose_no_soft_lock(seed: int) -> None:
    _sound(with_regions(generate(_sampled(seed)), seed))


@pytest.mark.parametrize("seed", range(150))
def test_dense_stories_lose_no_soft_lock(seed: int) -> None:
    _sound(with_regions(generate_dense(seed, when=seed % 2 == 0), seed))


@pytest.mark.parametrize("seed", range(100))
def test_assumes_and_groups_lose_no_soft_lock(seed: int) -> None:
    story = with_groups(generate_dense(seed, when=seed % 3 == 0), seed)
    _sound(with_regions(story, seed, assumes=True))


def test_the_oracle_is_not_vacuous() -> None:
    # Guard the guard: the families above must hold real regions, real
    # soft-locks inside them, proven region walks and region-proved dead code.
    regions = locks_inside = caught = dead = assumed = 0
    for seed in range(100):
        story = with_regions(
            with_groups(generate_dense(seed), seed), seed, assumes=True
        )
        verdict = referee(story)
        if verdict is None:
            continue
        regions += sum(r.proven and r.states > 0 for r in verdict.report.regions)
        locks_inside += len(verdict.locks & verdict.inside)
        caught += len(verdict.region_locks)
        dead += len(verdict.ghosts) + len(verdict.dead)
        assumed += sum(
            s.region is not None and s.region.assume is not None
            for s in story.scenes.values()
        )
    assert regions > 20
    assert locks_inside > 5
    assert caught >= locks_inside
    assert dead > 5
    assert assumed > 3


@pytest.mark.parametrize("seed", range(60))
def test_one_region_around_the_start_is_the_whole_walk(seed: int) -> None:
    # 10.2's identity: a region at the start with no exits and nothing leading
    # in is walked from the starting state alone, so it reports exactly the
    # whole walk's soft-locks.
    story = replace(generate_dense(seed, when=seed % 2 == 1), check="regions")
    start = story.scenes[story.start]
    if not start.choices:
        return
    live = live_at_entry(story, story.start, members(story, story.start))
    region = Region(
        reads_flags=tuple(sorted(n for k, n in live.bits if k == "flag")),
        reads_items=tuple(sorted(n for k, n in live.bits if k == "item")),
        reads_vars=tuple(sorted(live.vars)),
    )
    story = replace(
        story, scenes={**story.scenes, story.start: replace(start, region=region)}
    )
    verdict = referee(story)
    if verdict is None:
        return
    [result] = verdict.report.regions
    if not result.proven:
        return
    assert result.starts == 1
    assert {scene for _r, scene in verdict.region_locks} == verdict.locks


# --------------------------------------------------------------------------- #
# The fuzzers (benchmarks/fuzzgen.py): assume over every key and
# construct, exactly-one and item groups, the hub-and-venue shape, fractions;
# refereed against a brute-force engine walk as well as the whole walk
# --------------------------------------------------------------------------- #

_FUZZ = [
    ("uniform", range(200)),
    ("venue", range(60)),
    ("scaled", range(100)),
    ("scaled-venue", range(30)),
]


@pytest.mark.parametrize(
    ("family", "seed"),
    [(family, seed) for family, seeds in _FUZZ for seed in seeds],
)
def test_fuzzed_stories_lose_no_soft_lock(family: str, seed: int) -> None:
    assert referee_fuzz(copy.deepcopy(FAMILIES[family](seed))) == []


def _features(family: str, seeds: range) -> Counter[str]:
    """What the stories of one family actually exercise, once settled."""
    found: Counter[str] = Counter()
    for seed in seeds:
        story = settle(copy.deepcopy(FAMILIES[family](seed)))
        if story is None:
            continue
        found["stories"] += 1
        locks, _reached, _offered, complete = fuzz_engine(story)
        found["engine-complete"] += complete
        regions = {sid: s.region for sid, s in story.scenes.items() if s.region}
        for region in regions.values():
            assume = region.assume
            if assume is None:
                continue
            for name, present in (
                ("all", assume.all_flags),
                ("any", assume.any_flags),
                ("none", assume.none_flags),
                ("items", assume.items),
                ("vars", assume.var_checks),
                ("count", assume.count),
            ):
                found[f"assume-{name}"] += bool(present)
        for group in story.groups:
            found["group-exactly-one"] += group.exactly_one
            found["group-items"] += bool(group.items)
        report = analyze_story(story, max_states=30_000)
        walked = [r for r in report.regions if r.proven and r.states]
        found["regions-walked"] += len(walked)
        for result in walked:
            steps = _steps(story, result.members)
            read = _thresholds(story, result.members)
            found["inc-inside"] += any(name in steps for name in read)
        found["lock-caught"] += sum(
            f.code == "region-softlock" and f.scene in locks for f in report.findings
        )
        found["dead-proved"] += sum(
            f.code in ("ghost-scene", "dead-choice") for f in report.findings
        )
    return found


@pytest.mark.parametrize(
    ("family", "seeds", "floors"),
    [
        (
            "uniform",
            range(200),
            {
                "assume-all": 5,
                "assume-any": 5,
                "assume-none": 5,
                "assume-items": 3,
                "assume-vars": 5,
                "assume-count": 3,
                "group-exactly-one": 5,
                "group-items": 5,
                "regions-walked": 50,
                "lock-caught": 5,
                "dead-proved": 10,
                "engine-complete": 100,
            },
        ),
        (
            "venue",
            range(60),
            {
                "regions-walked": 40,
                "inc-inside": 20,
                "assume-vars": 10,
                "lock-caught": 5,
            },
        ),
    ],
    ids=["uniform", "venue"],
)
def test_the_fuzzers_are_not_vacuous(
    family: str, seeds: range, floors: dict[str, int]
) -> None:
    # Guard the guard, feature by feature: each soundness condition the
    # fuzzers are there to check must actually occur, often.
    found = _features(family, seeds)
    short = {k: (found[k], v) for k, v in floors.items() if found[k] < v}
    assert not short, f"{family}: {short} (all: {dict(found)})"
