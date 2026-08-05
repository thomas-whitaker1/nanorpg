"""The locked-hints addon: barred-path notes drawn beneath the choices."""

from __future__ import annotations

from nanorpg.engine.extensions.locked import LockedHintsAddon
from nanorpg.engine.models import Choice, Condition, Scene
from nanorpg.engine.state import GameState


def _scene_with(*choices: Choice) -> Scene:
    return Scene(id="here", text="...", choices=choices)


def test_locked_notes_surface_gated_out_hints() -> None:
    addon = LockedHintsAddon()
    scene = _scene_with(
        Choice("always", "a"),
        Choice(
            "Enter the vault",
            "vault",
            condition=Condition(items=("key",)),
            locked="The vault is locked.",
        ),
        # Gated out but without locked text -> stays hidden, never surfaced.
        Choice("secret", "s", condition=Condition(all_flags=("ghost",))),
    )
    # Without the key, the locked hint shows; the plain gated choice does not.
    assert addon.choice_notes(scene, GameState()) == ["The vault is locked."]
    # With the key, the choice is selectable, so it is no longer "locked".
    assert addon.choice_notes(scene, GameState(inventory=["key"])) == []


def test_locked_note_hidden_once_consumed() -> None:
    addon = LockedHintsAddon()
    scene = _scene_with(
        Choice(
            "Pull the lever",
            "here",
            condition=Condition(all_flags=("powered",)),
            locked="The lever will not budge.",
            once=True,
        ),
    )
    state = GameState()
    assert addon.choice_notes(scene, state) == ["The lever will not budge."]
    # Once consumed, it is gone entirely -- not even shown as locked.
    state.consumed.add("here#0")
    assert addon.choice_notes(scene, state) == []
