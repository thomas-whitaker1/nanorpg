"""The stateless command layer: the registry, help, and each command."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanorpg.engine.extensions import (
    DEFAULT_COMMANDS,
    HELP,
    INVENTORY,
    RESET,
    Command,
    CommandContext,
    UndoAddon,
    build_registry,
    help_text,
)
from nanorpg.engine.models import Scene, Story
from nanorpg.engine.state import GameState

# The full enabled set, the way Game assembles it (base + addon commands).
_ALL_COMMANDS = (*DEFAULT_COMMANDS, *UndoAddon().commands)


def make_story() -> Story:
    return Story(
        title="Tale",
        start="start",
        scenes={
            "start": Scene("start", "The beginning."),
            "deep": Scene("deep", "Further in."),
        },
        art={},
    )


def make_context(*, state: GameState | None = None) -> CommandContext:
    story = make_story()
    return CommandContext(
        story=story,
        save_path=Path("unused.nanosave"),
        state=state if state is not None else GameState(scene=story.start),
        commands=_ALL_COMMANDS,
    )


def test_reset_starts_over_with_fresh_state() -> None:
    ctx = make_context(state=GameState(scene="deep", inventory=["lantern"]))
    RESET.run(ctx)
    assert ctx.state.scene == "start"
    assert ctx.state.inventory == []
    assert ctx.notice == "You start over from the beginning."


def test_inventory_lists_held_items_in_pickup_order() -> None:
    ctx = make_context(state=GameState(scene="start", inventory=["rope", "lamp"]))
    INVENTORY.run(ctx)
    assert ctx.notice == "You are carrying: rope, lamp."
    assert ctx.state.inventory == ["rope", "lamp"]


def test_inventory_says_so_when_nothing_is_held() -> None:
    ctx = make_context()
    INVENTORY.run(ctx)
    assert ctx.notice == "You are not carrying anything."


def test_inventory_answers_to_inv() -> None:
    registry = build_registry(_ALL_COMMANDS)
    assert registry["inventory"] is INVENTORY
    assert registry["inv"] is INVENTORY


def test_help_command_renders_the_generated_listing() -> None:
    ctx = make_context()
    HELP.run(ctx)
    assert ctx.notice == help_text(_ALL_COMMANDS)


def test_help_text_is_generated_from_enabled_commands() -> None:
    # Base commands lead, addon-contributed `back` trails, then the core quit.
    assert help_text(_ALL_COMMANDS) == (
        "Commands: a number to pick a choice, or "
        "reset / save / load / inventory / help / back / quit."
    )
    # A trimmed set drops its words but always keeps the core quit.
    assert help_text((RESET,)) == (
        "Commands: a number to pick a choice, or reset / quit."
    )


def test_build_registry_maps_every_alias() -> None:
    registry = build_registry(_ALL_COMMANDS)
    assert registry["reset"] is RESET
    assert registry["restart"] is RESET
    assert registry["undo"].name == "back"


def test_build_registry_rejects_duplicate_alias() -> None:
    clash = Command(name="clash", aliases=frozenset({"reset"}), run=lambda _ctx: None)
    with pytest.raises(ValueError, match="defined twice"):
        build_registry([RESET, clash])


def test_build_registry_rejects_reserved_quit_word() -> None:
    sneaky = Command(name="sneaky", aliases=frozenset({"quit"}), run=lambda _ctx: None)
    with pytest.raises(ValueError, match="reserved quit word"):
        build_registry([sneaky])
