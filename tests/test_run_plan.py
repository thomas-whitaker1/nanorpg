"""Compile once, run many: the walk from any start state.

``walk_states`` is ``run_plan(compile_plan(story), [plan.start])``; the region
checks run one compiled plan from many arrival states, some carrying consumed
one-time choices no ``initial`` can express. Each such run must answer what
the real engine would from that state.
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import replace

import pytest

from benchmarks.densegen import generate_dense
from nanorpg.engine.analysis.walk import (
    compile_plan,
    live_fixpoint,
    run_plan,
    walk_states,
)
from nanorpg.engine.models import InitialState, Story
from nanorpg.engine.state import (
    GameState,
    available_choices,
    choice_key,
    commit_choice,
)


def test_liveness_flows_back_until_a_kill() -> None:
    # 0 -> 1 -> 2 reads bit 1; the edge 0 -> 1 kills it, 1 -> 2 does not.
    assert live_fixpoint([0, 0, 0b10], [(0, 1, 0b10), (1, 2, 0)]) == [0, 0b10, 0b10]
    # A loop reaches its fixpoint.
    assert live_fixpoint([0b1, 0], [(0, 1, 0), (1, 0, 0)]) == [0b1, 0b1]


def _oracle(
    story: Story, start: GameState
) -> tuple[set[str], set[str], set[tuple[str, int]]]:
    """Reached scenes, dead ends and offered choices, by brute force from ``start``."""

    def key(s: GameState) -> object:
        return (
            s.scene,
            frozenset(s.flags),
            frozenset(s.inventory),
            tuple(sorted(s.vars.items())),
            frozenset(s.consumed),
        )

    reached: set[str] = set()
    dead: set[str] = set()
    offered: set[tuple[str, int]] = set()
    seen = {key(start)}
    queue = deque([start])
    while queue and len(seen) < 20_000:
        state = queue.popleft()
        reached.add(state.scene)
        scene = story.scenes[state.scene]
        options = available_choices(scene, state)
        if not options:
            dead.add(state.scene)
        for index, choice in options:
            offered.add((state.scene, index))
            nxt = GameState(
                state.scene,
                set(state.flags),
                list(state.inventory),
                dict(state.vars),
                set(state.consumed),
            )
            commit_choice(scene, index, nxt)
            nxt.scene = choice.goto
            if key(nxt) not in seen:
                seen.add(key(nxt))
                queue.append(nxt)
    return reached, dead, offered


def _random_start(story: Story, rng: random.Random) -> GameState:
    flags = sorted(
        {
            n
            for s in story.scenes.values()
            for c in s.choices
            for g in c.gates
            for n in g.read_flags()
        }
    )
    items = sorted(
        {
            n
            for s in story.scenes.values()
            for c in s.choices
            for g in c.gates
            for n in g.read_items()
        }
    )
    vars_ = sorted(
        {
            n
            for s in story.scenes.values()
            for c in s.choices
            for g in c.gates
            for n in g.read_vars()
        }
    )
    once = [
        choice_key(sid, i)
        for sid, s in story.scenes.items()
        for i, c in enumerate(s.choices)
        if c.once
    ]
    return GameState(
        scene=rng.choice(sorted(story.scenes)),
        flags={f for f in flags if rng.random() < 0.5},
        inventory=[i for i in items if rng.random() < 0.5],
        vars={v: rng.choice([-2, 0, 1, 3]) for v in vars_},
        consumed={k for k in once if rng.random() < 0.5},
    )


def _encode(story: Story, state: GameState) -> tuple[object, int]:
    plan = compile_plan(story)
    return plan, plan.encode(
        state.scene,
        flags=state.flags,
        items=state.inventory,
        vars=state.vars,
        consumed=state.consumed,
    )


@pytest.mark.parametrize("seed", range(60))
def test_a_run_from_any_state_is_what_play_reaches(seed: int) -> None:
    story = generate_dense(seed, when=seed % 2 == 0)
    start = _random_start(story, random.Random(seed))
    plan = compile_plan(story)
    state = plan.encode(
        start.scene,
        flags=start.flags,
        items=start.inventory,
        vars=start.vars,
        consumed=start.consumed,
    )
    walk = run_plan(plan, [state], max_states=50_000)
    reached, dead, offered = _oracle(story, start)
    if walk.truncated:
        return
    assert walk.reachable == reached
    assert walk.dead_ends == dead
    assert walk.selectable == offered


@pytest.mark.parametrize("seed", range(30))
def test_a_run_without_consumed_choices_is_a_walk_from_that_initial(seed: int) -> None:
    story = generate_dense(seed)
    start = _random_start(story, random.Random(seed))
    moved = replace(
        story,
        start=start.scene,
        initial=InitialState(
            tuple(sorted(start.flags)),
            tuple(sorted(start.inventory)),
            tuple(sorted(start.vars.items())),
        ),
    )
    plan = compile_plan(story)
    state = plan.encode(
        start.scene, flags=start.flags, items=start.inventory, vars=start.vars
    )
    assert run_plan(plan, [state], max_states=20_000) == walk_states(
        moved, max_states=20_000
    )


def test_a_run_from_several_starts_is_their_union() -> None:
    for seed in range(20):
        story = generate_dense(seed)
        rng = random.Random(seed)
        firsts = [_random_start(story, rng) for _ in range(3)]
        plan = compile_plan(story)
        starts = [
            plan.encode(
                s.scene,
                flags=s.flags,
                items=s.inventory,
                vars=s.vars,
                consumed=s.consumed,
            )
            for s in firsts
        ]
        both = run_plan(plan, [*starts, starts[0]], max_states=50_000)
        alone = [run_plan(plan, [s], max_states=50_000) for s in starts]
        if both.truncated or any(a.truncated for a in alone):
            continue
        assert both.reachable == frozenset().union(*(a.reachable for a in alone))
        assert both.dead_ends == frozenset().union(*(a.dead_ends for a in alone))
        assert both.selectable == frozenset().union(*(a.selectable for a in alone))
        # Each route replays from the start it is credited to.
        for scene_id, route in both.routes.items():
            origin = firsts[both.origins[scene_id]]
            state = GameState(
                origin.scene,
                set(origin.flags),
                list(origin.inventory),
                dict(origin.vars),
                set(origin.consumed),
            )
            for index in route:
                here = story.scenes[state.scene]
                assert index in [i for i, _c in available_choices(here, state)]
                commit_choice(here, index, state)
                state.scene = here.choices[index].goto
            assert state.scene == scene_id
            assert available_choices(story.scenes[scene_id], state) == []


def test_a_single_start_names_no_origins() -> None:
    assert walk_states(generate_dense(3)).origins == {}


def test_run_plan_checks_its_budget() -> None:
    plan = compile_plan(generate_dense(1))
    with pytest.raises(ValueError, match="max_states must be at least 1"):
        run_plan(plan, [plan.start], max_states=0)
    with pytest.raises(ValueError, match="progress_every must be at least 1"):
        run_plan(plan, [plan.start], progress_every=0)
