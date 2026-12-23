"""The analysis walk answers what the original, obvious walk answered.

``benchmarks/reference_walk.py`` is a frozen copy of the original walk:
clone a ``GameState``, key it by frozensets, ask :mod:`nanorpg.engine.state`
about every condition. Since then the walk has been compiled for speed (which
must be invisible) and taught to forget state no condition can read again (the
liveness and floor folds, which merge states the reference keeps apart). So
the oracle here is:

- a walk the reference *finishes* must finish too, with an identical result --
  every scene reached, dead end, selectable choice, count total and shortest
  route -- except ``states_explored`` (never more) and ``depth_sizes`` (which
  the reference does not record), and identical findings from every check;
- under a cap the reference hits, the walk sees at least as much: a superset
  of every observation, with every route the reference found found again;
- every route the walk reports replays through the real engine to a real dead
  end.

The stories are synthetic -- ``benchmarks/storygen.py`` swept over its knobs,
and ``benchmarks/densegen.py``'s dense random ones -- the bundled ones, a
hand-built fixture reaching the corners a generator never writes, and the
review's counterexamples C1-C5, each of which a plausible-looking fold gets
wrong.
"""

from __future__ import annotations

import random
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from benchmarks.densegen import generate_dense
from benchmarks.reference_walk import reference_walk_states
from benchmarks.storygen import Knobs, generate
from nanorpg.engine.analysis import DEFAULT_CHECKS, WalkResult, walk_states
from nanorpg.engine.analysis.walk import _var_abstraction
from nanorpg.engine.loader import load_story
from nanorpg.engine.models import (
    Choice,
    Condition,
    CountCheck,
    Effect,
    InitialState,
    Scene,
    Story,
    VarCheck,
    VarOp,
)
from nanorpg.engine.state import available_choices, commit_choice, start_state

_CONTENT = Path(str(resources.files("nanorpg").joinpath("content")))


def _assert_replays(story: Story, walk: WalkResult) -> None:
    """Every route the walk reports leads, in real play, to a real dead end."""
    for scene_id, route in walk.routes.items():
        state = start_state(story)
        for index in route:
            scene = story.scenes[state.scene]
            assert index in [i for i, _ in available_choices(scene, state)]
            commit_choice(scene, index, state)
            state.scene = scene.choices[index].goto
        assert state.scene == scene_id
        assert available_choices(story.scenes[scene_id], state) == []


def _assert_agrees(story: Story, max_states: int) -> WalkResult:
    new = walk_states(story, max_states=max_states)
    old = reference_walk_states(story, max_states=max_states)
    _assert_replays(story, new)
    if not old.truncated:
        assert not new.truncated
        assert new.states_explored <= old.states_explored
        same = replace(new, states_explored=old.states_explored, depth_sizes=())
        assert same == old
        for check in DEFAULT_CHECKS:
            assert check.run(story, new) == check.run(story, old), check.name
        return new
    # The reference ran out of budget; the walk may have finished, and either
    # way saw everything the reference saw, by the same shortest routes.
    assert new.reachable >= old.reachable
    assert new.dead_ends >= old.dead_ends
    assert new.selectable >= old.selectable
    for key, totals in old.count_totals.items():
        assert new.count_totals[key] >= totals
    for scene_id, route in old.routes.items():
        assert new.routes[scene_id] == route
    return new


def _sampled_knobs(seed: int) -> Knobs:
    """A random small mix of every generator feature, seeded."""
    rng = random.Random(seed)
    return Knobs(
        seed=seed,
        chapters=rng.randint(1, 3),
        sides=rng.randint(1, 5),
        flags=rng.randint(0, 3),
        memory=rng.randint(0, 2),
        rising=rng.randint(0, 2),
        falling=rng.randint(0, 2),
        once=rng.randint(0, 3),
        counts=rng.randint(0, 2),
        items=rng.randint(0, 2),
        wander=rng.random() < 0.7,
        clear=rng.choice((0.0, 0.5, 1.0)),
    )


@pytest.mark.parametrize("seed", range(40))
def test_generated_story_agrees(seed: int) -> None:
    _assert_agrees(generate(_sampled_knobs(seed)), max_states=6_000)


@pytest.mark.parametrize("seed", range(150))
def test_dense_story_agrees(seed: int) -> None:
    _assert_agrees(generate_dense(seed), max_states=60_000)


@pytest.mark.parametrize("seed", range(150))
def test_dense_story_with_when_gates_agrees(seed: int) -> None:
    # A `when` is a second condition ANDed with `if`: the walk compiles the
    # pair together, and its reads must keep their state alive.
    _assert_agrees(generate_dense(seed, when=True), max_states=60_000)


@pytest.mark.parametrize("cap", [1, 2, 17, 500, 50_000, 500_000])
def test_a_capped_walk_sees_at_least_what_the_reference_sees(cap: int) -> None:
    _assert_agrees(generate(Knobs(chapters=2)), max_states=cap)


@pytest.mark.parametrize("seed", range(40))
@pytest.mark.parametrize("cap", [1, 2, 5, 13, 40, 150])
def test_a_capped_dense_walk_sees_at_least_what_the_reference_sees(
    seed: int, cap: int
) -> None:
    _assert_agrees(generate_dense(seed), max_states=cap)


def test_a_cap_past_32_bits_agrees() -> None:
    # State numbers outgrow 4-byte parent links only past 2**31 states; a cap
    # that high switches the walk to 8-byte links, which must change nothing.
    _assert_agrees(generate(Knobs(chapters=1)), max_states=2**40)


@pytest.mark.parametrize(
    "path", sorted(p for p in _CONTENT.iterdir() if p.is_dir()), ids=lambda p: p.name
)
def test_bundled_story_agrees(path: Path) -> None:
    _assert_agrees(load_story(path), max_states=500_000)


def test_the_fold_shrinks_a_story_whose_state_goes_dead() -> None:
    # Guard the guard: chapter seams clear flags and once keys go stale, so the
    # fold must merge a lot here, or the agreement above would prove little.
    story = generate(Knobs(chapters=2))
    folded = walk_states(story)
    exact = reference_walk_states(story)
    assert folded.states_explored * 4 < exact.states_explored


def _corners() -> Story:
    """A story touching every state feature the walk encodes."""
    rise = Effect(var_ops=(VarOp("score", "inc", 1.5), VarOp("fame", "inc", 2)))
    scenes = {
        "start": Scene(
            "start",
            "Start.",
            (
                Choice(
                    "twice-counted",
                    "mid",
                    condition=Condition(
                        count=CountCheck(("a", "a", "b"), ("key",), (("gte", 3),))
                    ),
                ),
                Choice(
                    "flip",
                    "mid",
                    effect=Effect(
                        set_flags=(("a", True), ("b", True), ("a", False)),
                        add_items=("key", "coin"),
                        remove_items=("coin",),
                        var_ops=(VarOp("noise", "inc", 1),),
                    ),
                    once=True,
                ),
                Choice("climb", "start", effect=rise, once=True),
                Choice(
                    "climb-more",
                    "start",
                    effect=rise,
                    condition=Condition(var_checks=(VarCheck("score", "lt", 4.5),)),
                ),
                Choice(
                    "spend",
                    "mid",
                    effect=Effect(
                        remove_items=("map",),
                        var_ops=(VarOp("gold", "inc", -2), VarOp("gold", "inc", 1)),
                    ),
                    condition=Condition(var_checks=(VarCheck("gold", "gte", 1),)),
                ),
                Choice(
                    "onward",
                    "mid",
                    condition=Condition(var_checks=(VarCheck("fame", "gte", 5),)),
                ),
                Choice(
                    "windowed",
                    "end",
                    condition=Condition(
                        any_flags=("b",),
                        count=CountCheck(("a",), (), (("gte", 0),)),
                    ),
                    when=Condition(
                        any_flags=("a", "c"),
                        none_flags=("c",),
                        count=CountCheck(("b",), ("key",), (("gte", 2),)),
                        var_checks=(VarCheck("score", "gte", 3),),
                    ),
                ),
                Choice(
                    "window-only",
                    "mid",
                    when=Condition(any_flags=("c",), items=("key",)),
                ),
            ),
        ),
        "mid": Scene(
            "mid",
            "Middle.",
            (
                Choice(
                    "any",
                    "start",
                    condition=Condition(any_flags=("a", "b"), none_flags=("c",)),
                    effect=Effect(set_flags=(("c", True), ("a", True))),
                ),
                Choice(
                    "holding",
                    "end",
                    condition=Condition(
                        all_flags=("b",),
                        items=("key",),
                        var_checks=(
                            VarCheck("score", "gt", 2.5),
                            VarCheck("score", "lte", 9),
                            VarCheck("gold", "ne", 7),
                        ),
                    ),
                ),
                Choice(
                    "exact",
                    "end",
                    condition=Condition(var_checks=(VarCheck("gold", "eq", 0),)),
                    effect=Effect(var_ops=(VarOp("gold", "set", 3),)),
                ),
                Choice(
                    "range",
                    "start",
                    condition=Condition(
                        count=CountCheck(("c",), ("key", "map", "coin"), (("lte", 2),))
                    ),
                    once=True,
                ),
                Choice("stuck", "trap", condition=Condition(none_flags=("a",))),
            ),
        ),
        "trap": Scene(
            "trap",
            "Gated shut.",
            (Choice("never", "end", condition=Condition(items=("map",))),),
        ),
        "end": Scene("end", "The end."),
    }
    initial = InitialState(
        flags=("b",), items=("map",), vars=(("score", 1.0), ("gold", 2), ("fame", 20))
    )
    return Story("Corners", "start", scenes, {}, initial=initial)


@pytest.mark.parametrize("cap", [3, 40, 10_000])
def test_corner_cases_agree(cap: int) -> None:
    _assert_agrees(_corners(), max_states=cap)


def test_corner_fixture_is_not_trivial() -> None:
    # Guard the guard: the fixture must actually branch, dead-end and gate.
    walk = walk_states(_corners())
    assert walk.states_explored > 10
    assert {"end", "trap"} <= walk.dead_ends
    assert walk.count_totals


# --------------------------------------------------------------------------- #
# The review's counterexamples: each defeats one plausible-looking fold
# --------------------------------------------------------------------------- #


def _story(scenes: dict[str, Any], **initial: Any) -> Story:
    parsed = {sid: Scene.from_dict(sid, body) for sid, body in scenes.items()}
    return Story("Case", "a", parsed, {}, initial=InitialState.from_dict(initial))


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _gated(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


_END: dict[str, Any] = {"text": "The end."}

#: C1: an `inc` reads the old value, so it must not end a var's liveness.
_C1 = {
    "a": {"text": "t", "choices": [_go("b", effect={"vars": {"x": {"inc": 1}}})]},
    "b": {"text": "t", "choices": [_go("c", effect={"vars": {"x": {"inc": 1}}})]},
    "c": {"text": "t", "choices": [_gated("end", {"vars": {"x": {"gte": 2}}})]},
    "end": _END,
}
#: C2: a one-time choice reads its own consumed bit.
_C2 = {"a": {"text": "t", "choices": [_go("a", once=True)]}}
#: C3: a count is observed (its totals) even when nothing else reads its flags.
_C3 = {
    "a": {"text": "t", "choices": [_go("b", effect={"flags": {"p": True, "q": True}})]},
    "b": {
        "text": "t",
        "choices": [
            _gated("end", {"count": {"flags": ["p", "q", "r"], "gte": 3}}),
            _gated("end", {"none": ["r"]}, effect={"flags": {"r": True}}),
        ],
    },
    "end": _END,
}
#: C4: a floor at the lowest threshold itself breaks `eq`.
_C4 = {
    "a": {
        "text": "t",
        "choices": [
            _go("a", once=True, effect={"vars": {"hp": {"inc": -2}}}),
            _go("a", once=True, effect={"vars": {"hp": {"inc": -2}}}),
            _gated("end", {"vars": {"hp": {"eq": 1}}}),
            _go("end"),
        ],
    },
    "end": _END,
}
#: C5: "nothing below zero matters" is wrong for a negative threshold.
_C5 = {
    "a": {
        "text": "t",
        "choices": [
            _go("a", once=True, effect={"vars": {"debt": {"inc": -1}}}),
            _go("a", once=True, effect={"vars": {"debt": {"inc": -1}}}),
            _gated("end", {"vars": {"debt": {"lte": -2}}}),
        ],
    },
    "end": _END,
}

#: C6: a `when` is a read like `if`, so the state it names must stay alive.
_C6 = {
    "a": {
        "text": "t",
        "choices": [_go("b", effect={"flags": {"p": True}}), _go("b")],
    },
    "b": {
        "text": "t",
        "choices": [
            _go("end", when={"all": ["p"], "vars": {"x": {"gte": 0}}}),
            _go("end", when={"none": ["p"]}),
        ],
    },
    "end": _END,
}


@pytest.mark.parametrize(
    ("scenes", "initial"),
    [
        (_C1, {}),
        (_C2, {}),
        (_C3, {}),
        (_C4, {"vars": {"hp": 4}}),
        (_C5, {}),
        (_C6, {}),
    ],
    ids=[
        "C1-inc-reads",
        "C2-once-reads-itself",
        "C3-count-reads",
        "C4",
        "C5",
        "C6-when-reads",
    ],
)
def test_review_counterexample_agrees(
    scenes: dict[str, Any], initial: dict[str, Any]
) -> None:
    _assert_agrees(_story(scenes, **initial), max_states=10_000)


def test_a_var_falling_forever_now_finishes() -> None:
    # The floor fold turns an unbounded fall into a finite walk: once `t` is
    # below every threshold it is compared with, its exact value stops mattering.
    story = _story(
        {
            "a": {
                "text": "t",
                "choices": [
                    _go("a", effect={"vars": {"t": {"inc": -1}}}),
                    _gated("end", {"vars": {"t": {"lt": -3, "ne": -5}}}),
                ],
            },
            "end": _END,
        }
    )
    assert reference_walk_states(story, max_states=5_000).truncated
    walk = _assert_agrees(story, max_states=5_000)
    assert not walk.truncated
    assert walk.routes["end"] == (0, 0, 0, 0, 1)


# --------------------------------------------------------------------------- #
# Tight saturation: the top (or bottom) threshold joins the
# saturated class exactly when no operator there can tell it from beyond
# --------------------------------------------------------------------------- #


def _rising(op: str, *, back: bool = False) -> Story:
    """`x` climbs by one-time steps past 2, gated `op 2`; `back` drops it below."""
    steps = [_go("a", once=True, effect={"vars": {"x": {"inc": 1}}})] * 4
    if back:
        steps.append(_go("a", once=True, effect={"vars": {"x": {"inc": -3}}}))
    return _story(
        {
            "a": {
                "text": "t",
                "choices": [*steps, _gated("end", {"vars": {"x": {op: 2}}})],
            },
            "end": _END,
        }
    )


def _falling(op: str) -> Story:
    """`x` drops by one-time steps past -2, gated `op -2`."""
    steps = [_go("a", once=True, effect={"vars": {"x": {"inc": -1}}})] * 4
    return _story(
        {
            "a": {
                "text": "t",
                "choices": [*steps, _gated("end", {"vars": {"x": {op: -2}}})],
            },
            "end": _END,
        }
    )


@pytest.mark.parametrize(
    ("op", "inclusive"),
    [
        ("gte", True),
        ("lt", True),
        ("gt", False),
        ("lte", False),
        ("eq", False),
        ("ne", False),
    ],
)
def test_the_ceiling_takes_its_threshold_only_for_gte_and_lt(
    op: str, inclusive: bool
) -> None:
    story = _rising(op)
    abstraction = _var_abstraction(story)
    assert abstraction.ceiling == {"x": 2}
    assert ("x" in abstraction.ceiling_inclusive) is inclusive
    _assert_agrees(story, max_states=10_000)


@pytest.mark.parametrize(
    ("op", "inclusive"),
    [
        ("lte", True),
        ("gt", True),
        ("gte", False),
        ("lt", False),
        ("eq", False),
        ("ne", False),
    ],
)
def test_the_floor_takes_its_threshold_only_for_lte_and_gt(
    op: str, inclusive: bool
) -> None:
    story = _falling(op)
    abstraction = _var_abstraction(story)
    assert abstraction.floor == {"x": -2}
    assert ("x" in abstraction.floor_inclusive) is inclusive
    _assert_agrees(story, max_states=10_000)


def test_one_operator_that_tells_the_top_apart_keeps_it_apart() -> None:
    # `gte 2` alone would fold 2 into the top class; an `eq 2` elsewhere on
    # the same threshold must stop it.
    story = _rising("gte")
    eq = Scene.from_dict(
        "b", {"text": "t", "choices": [_gated("a", {"vars": {"x": {"eq": 2}}})]}
    )
    story = replace(story, scenes={**story.scenes, "b": eq})
    assert "x" not in _var_abstraction(story).ceiling_inclusive


def test_a_gte_top_shrinks_the_walk() -> None:
    # The same climb, gated `gte` (inclusive) and `gt` (not): the inclusive
    # class holds one fewer value, so fewer states are explored.
    def climb(op: str) -> Story:
        return _story(
            {
                "a": {
                    "text": "t",
                    "choices": [
                        _go("a", effect={"vars": {"x": {"inc": 1}}}),
                        _gated("end", {"vars": {"x": {op: 2}}}),
                    ],
                },
                "end": _END,
            }
        )

    tight = walk_states(climb("gte"))
    loose = walk_states(climb("gt"))
    assert tight.states_explored == loose.states_explored - 1


#: S1: `gt c` tells `c` from above it, so `c` must stay out of the top class.
_S1 = _rising("gt")
#: S2: a var that also falls cannot be saturated at all, tight or not.
_S2 = _rising("gte", back=True)


@pytest.mark.parametrize("story", [_S1, _S2], ids=["S1-gt-top", "S2-falls-back"])
def test_tight_saturation_counterexample_agrees(story: Story) -> None:
    _assert_agrees(story, max_states=10_000)
