"""Effect application and `once` enforcement."""

from __future__ import annotations

from nanorpg.engine.models import Choice, Condition, Effect, Scene, VarOp
from nanorpg.engine.state import (
    GameState,
    apply_effect,
    available_choices,
    commit_choice,
)


def test_effect_sets_and_clears_flags() -> None:
    state = GameState(flags={"gate_open"})
    apply_effect(Effect(set_flags=(("met_witch", True), ("gate_open", False))), state)
    assert state.flags == {"met_witch"}


def test_effect_adds_items_without_duplicates() -> None:
    state = GameState(inventory=["lantern"])
    apply_effect(Effect(add_items=("lantern", "key")), state)
    assert state.inventory == ["lantern", "key"]


def test_effect_removes_items() -> None:
    state = GameState(inventory=["coin", "lantern"])
    apply_effect(Effect(remove_items=("coin",)), state)
    assert state.inventory == ["lantern"]
    # Removing something not held is a no-op, not an error.
    apply_effect(Effect(remove_items=("ruby",)), state)
    assert state.inventory == ["lantern"]


def test_effect_var_inc_from_missing_defaults_to_zero() -> None:
    state = GameState()
    apply_effect(Effect(var_ops=(VarOp("gold", "inc", -5),)), state)
    assert state.vars["gold"] == -5


def test_effect_var_set_overwrites() -> None:
    state = GameState(vars={"score": 3})
    apply_effect(Effect(var_ops=(VarOp("score", "set", 10),)), state)
    assert state.vars["score"] == 10


def test_none_effect_is_a_noop() -> None:
    state = GameState(flags={"a"}, inventory=["x"], vars={"g": 1})
    apply_effect(None, state)
    assert state == GameState(flags={"a"}, inventory=["x"], vars={"g": 1})


def _scene_with(*choices: Choice) -> Scene:
    return Scene(id="here", text="...", choices=choices)


def test_available_choices_filters_on_conditions() -> None:
    scene = _scene_with(
        Choice("always", "a"),
        Choice("needs lantern", "b", condition=Condition(items=("lantern",))),
    )
    visible = available_choices(scene, GameState())
    assert [label for _, label in ((i, c.label) for i, c in visible)] == ["always"]

    with_lantern = available_choices(scene, GameState(inventory=["lantern"]))
    assert len(with_lantern) == 2


def test_once_choice_disappears_after_being_taken() -> None:
    scene = _scene_with(
        Choice("take cake", "here", effect=Effect(add_items=("cake",)), once=True),
        Choice("leave", "outside"),
    )
    state = GameState()

    # Initially the one-time choice is offered.
    assert [i for i, _ in available_choices(scene, state)] == [0, 1]

    commit_choice(scene, 0, state)

    # Its effect applied, and it is now consumed and filtered out.
    assert state.inventory == ["cake"]
    assert [i for i, _ in available_choices(scene, state)] == [1]


def test_non_once_choice_repeats() -> None:
    scene = _scene_with(Choice("knock", "here"))
    state = GameState()
    commit_choice(scene, 0, state)
    commit_choice(scene, 0, state)
    assert [i for i, _ in available_choices(scene, state)] == [0]
    assert state.consumed == set()


def test_once_is_keyed_per_scene_and_index() -> None:
    scene_a = Scene("a", "...", (Choice("x", "a", once=True),))
    scene_b = Scene("b", "...", (Choice("x", "b", once=True),))
    state = GameState()
    commit_choice(scene_a, 0, state)
    # Same index in a different scene is independent.
    assert [i for i, _ in available_choices(scene_a, state)] == []
    assert [i for i, _ in available_choices(scene_b, state)] == [0]
