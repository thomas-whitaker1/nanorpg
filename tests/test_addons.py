"""The addon framework and the undo addon (history + the `back` command)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanorpg.engine.extensions import (
    LOAD,
    RESET,
    SAVE,
    Addon,
    CommandContext,
    DeclaredState,
    LockedHintsAddon,
    StatusLineAddon,
    UndoAddon,
    build_addons,
    default_addons,
)
from nanorpg.engine.models import AddonSpec, ContentError, Scene, Story
from nanorpg.engine.state import GameState


def make_story() -> Story:
    return Story(
        title="Tale",
        start="start",
        scenes={"start": Scene("start", "Begin."), "deep": Scene("deep", "In.")},
        art={},
    )


def make_context(state: GameState) -> CommandContext:
    return CommandContext(
        story=make_story(),
        save_path=Path("unused.nanosave"),
        state=state,
        commands=(),
    )


def test_base_addon_contributes_nothing_and_hooks_are_noops() -> None:
    addon = Addon()
    state = GameState(scene="start")
    scene = make_story().scenes["start"]
    assert addon.commands == ()
    assert addon.before_transition(state) is None
    assert addon.before_command(SAVE, state) is None
    assert addon.after_command(SAVE, state) is None
    assert addon.header_lines(state) == ()
    assert addon.choice_notes(scene, state) == ()
    assert addon.declared_state() == DeclaredState()


def test_build_addons_resolves_declared_names_and_options() -> None:
    addons = build_addons(
        [
            AddonSpec("undo"),
            AddonSpec("locked"),
            AddonSpec("status", {"vars": ["vigor"], "items": True}),
        ]
    )
    assert [type(addon) for addon in addons] == [
        UndoAddon,
        LockedHintsAddon,
        StatusLineAddon,
    ]


def test_build_addons_rejects_an_unknown_addon_name() -> None:
    with pytest.raises(ContentError, match="unknown addon 'fly'"):
        build_addons([AddonSpec("fly")])


def test_build_addons_rejects_options_on_an_optionless_addon() -> None:
    # The base from_options refuses options; build_addons names the addon.
    with pytest.raises(ContentError, match="addon 'undo': takes no options"):
        build_addons([AddonSpec("undo", {"depth": 3})])


def test_build_addons_rejects_a_non_ascii_option_name() -> None:
    # The name would be quoted back in the message; it must not reach output.
    with pytest.raises(ContentError, match=r"addon option name contains a non-ASCII"):
        build_addons([AddonSpec("undo", {"été": 1})])


@pytest.mark.parametrize("name", ["undo", "locked", "status"])
def test_build_addons_rejects_a_name_declared_twice(name: str) -> None:
    # Two undos would both claim `back` and crash at launch; two status bars
    # would draw the HUD twice. Refused at load, where --validate sees it.
    with pytest.raises(ContentError, match=f"declares addon '{name}' more than once"):
        build_addons([AddonSpec(name), AddonSpec(name)])


def test_a_bare_addon_name_is_vetted_as_content() -> None:
    with pytest.raises(ContentError, match=r"addon name contains a non-ASCII"):
        AddonSpec.from_dict("undé")


def test_default_addons_are_fresh_independent_instances() -> None:
    first, second = default_addons()[0], default_addons()[0]
    assert isinstance(first, UndoAddon)
    assert first is not second  # per-game state must not be shared


def test_back_returns_to_a_snapshot_taken_before_a_transition() -> None:
    undo = UndoAddon()
    back = undo.commands[0]
    assert back.name == "back"

    undo.before_transition(GameState(scene="start", inventory=["lantern"]))
    ctx = make_context(GameState(scene="deep"))
    back.run(ctx)
    assert ctx.state.scene == "start"
    assert ctx.state.inventory == ["lantern"]
    assert ctx.notice == "You step back."


def test_snapshots_are_deep_copies() -> None:
    undo = UndoAddon()
    live = GameState(scene="start", inventory=["lantern"])
    undo.before_transition(live)
    live.inventory.append("key")  # mutate after snapshot

    ctx = make_context(GameState(scene="deep"))
    undo.commands[0].run(ctx)
    assert ctx.state.inventory == ["lantern"]  # snapshot unaffected


def test_back_with_no_history_reports_and_holds_state() -> None:
    undo = UndoAddon()
    ctx = make_context(GameState(scene="deep"))
    undo.commands[0].run(ctx)
    assert ctx.state.scene == "deep"
    assert ctx.notice == "There is nowhere to go back to."


def test_reset_is_snapshotted_so_it_can_be_undone() -> None:
    undo = UndoAddon()
    undo.before_command(RESET, GameState(scene="deep", inventory=["lantern"]))
    ctx = make_context(GameState(scene="start"))  # post-reset state
    undo.commands[0].run(ctx)  # back
    assert ctx.state.scene == "deep"
    assert ctx.state.inventory == ["lantern"]


def test_non_reset_command_is_not_snapshotted() -> None:
    undo = UndoAddon()
    undo.before_command(SAVE, GameState(scene="deep"))  # not reset: no snapshot
    ctx = make_context(GameState(scene="start"))
    undo.commands[0].run(ctx)  # back finds nothing
    assert ctx.notice == "There is nowhere to go back to."


def test_load_clears_history() -> None:
    undo = UndoAddon()
    undo.before_transition(GameState(scene="start"))
    undo.after_command(LOAD, GameState(scene="deep"))  # a load wipes the timeline
    ctx = make_context(GameState(scene="deep"))
    undo.commands[0].run(ctx)  # back finds nothing
    assert ctx.notice == "There is nowhere to go back to."


def test_non_load_command_does_not_clear_history() -> None:
    undo = UndoAddon()
    undo.before_transition(GameState(scene="start", inventory=["lantern"]))
    undo.after_command(SAVE, GameState(scene="deep"))  # not load: history kept
    ctx = make_context(GameState(scene="deep"))
    undo.commands[0].run(ctx)
    assert ctx.state.scene == "start"
