"""Random region declarations for an existing story -- the differential harness.

The compositional check is refereed against the whole walk on stories
small enough to walk whole. :func:`with_regions` turns any such story into a
``"check": "regions"`` one: it picks random entry scenes and random exits,
fills each region's ``reads`` with exactly what the analyzer computes as live
at the entry (so the declarations are well-formed by construction), optionally
adds random ``assume`` conditions, and drops every region whose static checks
fail. :func:`with_groups` adds a random exclusive group that holds by
construction. Deterministic for a given seed.

``python -m benchmarks.regiongen`` prints the over-report rate (design risk
K1) over the same story families the tests use.
"""

from __future__ import annotations

import argparse
import copy
import random
from dataclasses import replace

from nanorpg.engine.analysis import analyze_story, walk_states
from nanorpg.engine.analysis.groups import group_broken
from nanorpg.engine.analysis.regions import (
    live_at_entry,
    members,
    region_scenes,
    region_statics,
)
from nanorpg.engine.models import Condition, Effect, Group, Region, Story, VarCheck
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
    start_state,
)
from nanorpg.engine.validator import reachable_scenes

__all__ = ["Verdict", "referee", "with_groups", "with_regions"]


def with_regions(story: Story, seed: int, *, assumes: bool = False) -> Story:
    """``story`` in ``regions`` mode with random regions that pass their statics."""
    rng = random.Random(seed)
    linked = sorted(reachable_scenes(story))
    choosers = [s for s in linked if story.scenes[s].choices]
    entries = rng.sample(choosers, rng.randint(0, (len(choosers) + 1) // 2))
    scenes = dict(story.scenes)
    for entry in entries:
        others = [s for s in linked if s != entry]
        exits = rng.sample(others, rng.randint(0, min(3, len(others))))
        scenes[entry] = replace(scenes[entry], region=Region(exits=tuple(exits)))
    draft = replace(story, scenes=scenes, check="regions")
    for entry in entries:
        live = live_at_entry(draft, entry, members(draft, entry))
        region = scenes[entry].region
        assert region is not None
        assume = _random_assume(rng, live.bits, live.vars) if assumes else None
        scenes[entry] = replace(
            scenes[entry],
            region=replace(
                region,
                reads_flags=tuple(sorted(n for k, n in live.bits if k == "flag")),
                reads_items=tuple(sorted(n for k, n in live.bits if k == "item")),
                reads_vars=tuple(sorted(live.vars)),
                assume=assume,
            ),
        )
    declared = replace(story, scenes=scenes, check="regions")
    for statics in region_statics(declared):
        if statics.proof_void:
            scenes[statics.entry] = replace(scenes[statics.entry], region=None)
    return replace(story, scenes=scenes, check="regions")


def _random_assume(
    rng: random.Random, bits: frozenset[tuple[str, str]], names: frozenset[str]
) -> Condition | None:
    flags = sorted(n for k, n in bits if k == "flag")
    roll = rng.random()
    if flags and roll < 0.35:
        return Condition(none_flags=(rng.choice(flags),))
    if flags and roll < 0.55:
        return Condition(all_flags=(rng.choice(flags),))
    if names and roll < 0.85:
        name = rng.choice(sorted(names))
        low = rng.choice((-3, -1, 0, 1))
        return Condition(
            var_checks=(
                VarCheck(name, "gte", low),
                VarCheck(name, "lte", low + rng.choice((2, 5, 10))),
            )
        )
    return None


def with_groups(story: Story, seed: int) -> Story:
    """``story`` plus one exclusive group over 2-3 of its flags, kept true.

    Every effect that sets a member true also clears the others; the start
    keeps at most one. Returned unchanged when it has too few flags.
    """
    rng = random.Random(seed)
    flags = sorted(
        {
            name
            for scene in story.scenes.values()
            for choice in scene.choices
            if choice.effect is not None
            for name, on in choice.effect.set_flags
            if on
        }
    )
    if len(flags) < 2:
        return story
    group = rng.sample(flags, min(len(flags), rng.randint(2, 3)))

    def guarded(effect: Effect | None) -> Effect | None:
        if effect is None:
            return None
        writes = list(effect.set_flags)
        for name, on in effect.set_flags:
            if on and name in group:
                writes = [(n, v) for n, v in writes if n not in group]
                writes += [(n, n == name) for n in group]
        return replace(effect, set_flags=tuple(writes))

    scenes = {
        sid: replace(
            scene,
            choices=tuple(replace(c, effect=guarded(c.effect)) for c in scene.choices),
        )
        for sid, scene in story.scenes.items()
    }
    first = [f for f in story.initial.flags if f in group][:1]
    initial = replace(
        story.initial,
        flags=tuple(f for f in story.initial.flags if f not in group) + tuple(first),
    )
    grouped = replace(
        story,
        scenes=scenes,
        initial=initial,
        groups=(Group("g", tuple(sorted(group))),),
    )
    assert group_broken(grouped) == []
    return grouped


class Verdict:
    """The compositional check of one story, refereed against its whole walk."""

    def __init__(self, story: Story, max_states: int = 60_000) -> None:
        self.story = story
        self.whole = walk_states(replace(story, check="whole"), max_states=max_states)
        self.report = analyze_story(story, max_states=max_states)
        self.locks = {s for s in self.whole.dead_ends if story.scenes[s].choices}
        self.inside = region_scenes(story)
        found = self.report.findings
        self.not_total = {
            f.scene for f in found if f.code in ("not-total", "not-total-undecided")
        }
        self.region_locks = {
            (f.message.split("'")[1], f.scene)
            for f in found
            if f.code == "region-softlock"
        }
        self.ghosts = {f.scene for f in found if f.code == "ghost-scene"}
        self.dead = {(f.scene, f.choice) for f in found if f.code == "dead-choice"}

    @property
    def flagged(self) -> set[str]:
        """Every scene the compositional check says may strand the player."""
        return {s for s in self.not_total if s} | {s for _r, s in self.region_locks}

    @property
    def over_reports(self) -> set[str]:
        """Flagged scenes the whole walk proves can never strand anyone."""
        return self.flagged - self.locks

    def misses(self) -> list[str]:
        """Every way the compositional check is unsound on this story."""
        problems: list[str] = []
        proven = {r.id: r for r in self.report.regions if r.proven}
        for scene in sorted(self.locks):
            if scene not in self.inside:
                if scene not in self.not_total:
                    problems.append(f"soft-lock at {scene} not flagged by the lint")
                continue
            for region in proven.values():
                if (
                    scene in region.members
                    and (region.id, scene) not in self.region_locks
                ):
                    problems.append(
                        f"region {region.id} missed the soft-lock at {scene}"
                    )
        for scene in sorted(s for s in self.ghosts if s):
            if scene in self.whole.reachable:
                problems.append(f"{scene} called dead, but play reaches it")
        for scene, choice in sorted(self.dead, key=str):
            if (scene, choice) in self.whole.selectable:
                problems.append(
                    f"{scene} choice {choice} called dead, but play offers it"
                )
        problems += self._reach_misses()
        return problems

    def _reach_misses(self) -> list[str]:
        """Reachable means reachable; dead means dead; nothing is lost."""
        reach = self.report.reach
        if reach is None:
            return []
        problems = [
            f"{scene} confirmed, but play never reaches it"
            for scene in sorted(reach.scenes - self.whole.reachable)
        ]
        problems += [
            f"{pair} confirmed, but play never offers it"
            for pair in sorted(reach.choices - self.whole.selectable)
        ]
        for target in reach.dead:
            alive = (
                target in self.whole.reachable
                if isinstance(target, str)
                else target in self.whole.selectable
            )
            if alive:
                problems.append(f"{target} proved dead, but play reaches it")
        for ending, route in self.report.routes.items():
            played = _replayed(self.story, route)
            if played != ending:
                problems.append(f"the witness for {ending} ends at {played}")
        if not self.report.endings and self.whole.terminal_reached:
            endings = {
                s for s in self.whole.dead_ends if not self.story.scenes[s].choices
            }
            if endings:
                problems.append("no ending confirmed, but play reaches one")
        return problems

    @property
    def unconfirmed(self) -> int:
        """Targets the witness search left open (a cost, not a miss)."""
        reach = self.report.reach
        return 0 if reach is None else len(reach.unconfirmed)


def engine_walk(
    story: Story, cap: int = 20_000
) -> tuple[set[str], set[str], set[tuple[str, int]]] | None:
    """Soft-locks, scenes reached and choices offered, by brute force over real
    engine states -- independent of everything in ``analysis/``; ``None`` past
    ``cap`` states."""
    first = start_state(story)

    def key(g: GameState) -> object:
        return (
            g.scene,
            frozenset(g.flags),
            frozenset(g.inventory),
            tuple(sorted((k, repr(v)) for k, v in g.vars.items() if v != 0)),
            frozenset(g.consumed),
        )

    seen = {key(first)}
    todo = [first]
    locks: set[str] = set()
    reached: set[str] = set()
    offered: set[tuple[str, int]] = set()
    while todo:
        state = todo.pop()
        scene = story.scenes[state.scene]
        reached.add(scene.id)
        options = available_choices(scene, state)
        if scene.choices and not options:
            locks.add(scene.id)
        for index, choice in options:
            offered.add((scene.id, index))
            nxt = copy.deepcopy(state)
            commit_choice(scene, index, nxt)
            nxt.scene = choice.goto
            if key(nxt) not in seen:
                if len(seen) >= cap:
                    return None
                seen.add(key(nxt))
                todo.append(nxt)
    return locks, reached, offered


def _replayed(story: Story, route: tuple[int, ...]) -> str | None:
    """Where ``route`` ends in the real engine (an ending only), else ``None``.

    Written independently of the search's own replay, on purpose.
    """
    state = start_state(story)
    for index in route:
        scene = story.scenes[state.scene]
        if index not in [i for i, _c in available_choices(scene, state)]:
            return None
        commit_choice(scene, index, state)
        state.scene = scene.choices[index].goto
    end = story.scenes[state.scene]
    return state.scene if not end.choices else None


def referee(story: Story, max_states: int = 60_000) -> Verdict | None:
    """The verdict on ``story``, or ``None`` when its whole walk does not finish."""
    verdict = Verdict(story, max_states)
    return None if verdict.whole.truncated else verdict


def main() -> None:
    from benchmarks.densegen import generate_dense
    from benchmarks.storygen import Knobs, generate

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, default=200)
    args = parser.parse_args()
    families = {
        "storygen": lambda s: with_regions(generate(Knobs(seed=s, chapters=2)), s),
        "densegen": lambda s: with_regions(generate_dense(s, when=s % 2 == 0), s),
        "densegen+assume+groups": lambda s: with_regions(
            with_groups(generate_dense(s), s), s, assumes=True
        ),
    }
    for name, make in families.items():
        flagged = over = locks = regions = stories = open_ = 0
        for seed in range(args.seeds):
            verdict = referee(make(seed))
            if verdict is None:
                continue
            assert verdict.misses() == [], verdict.misses()
            stories += 1
            regions += len(verdict.report.regions)
            flagged += len(verdict.flagged)
            over += len(verdict.over_reports)
            locks += len(verdict.locks)
            open_ += verdict.unconfirmed
        rate = over / flagged if flagged else 0.0
        print(
            f"{name}: {stories} stories, {regions} regions, {locks} real soft-locks, "
            f"{flagged} flagged, {over} over-reports ({rate:.0%} of flagged), "
            f"{open_} targets unconfirmed"
        )


if __name__ == "__main__":
    main()
