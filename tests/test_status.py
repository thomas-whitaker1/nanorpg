"""The status-line addon: HUD formatting and its opt-in contract."""

from __future__ import annotations

import io

import pytest

from nanorpg.engine.extensions import StatusLineAddon, default_addons
from nanorpg.engine.game import Game
from nanorpg.engine.models import Choice, ContentError, Effect, Scene, Story, VarOp
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import GameState


def test_vars_are_shown_with_missing_reading_as_zero() -> None:
    addon = StatusLineAddon(vars=("vigor", "charis", "silver"))
    state = GameState(scene="x", vars={"vigor": 3, "charis": 2})
    assert addon.header_lines(state) == ("vigor 3   charis 2   silver 0",)


def test_var_values_drop_trailing_zero_but_keep_fractions() -> None:
    addon = StatusLineAddon(vars=("hp", "rate"))
    state = GameState(scene="x", vars={"hp": 5.0, "rate": 2.5})
    assert addon.header_lines(state) == ("hp 5   rate 2.5",)


def test_inventory_segment_is_optional_and_handles_empty() -> None:
    held = StatusLineAddon(items=True)
    assert held.header_lines(GameState(scene="x", inventory=["lantern", "key"])) == (
        "items: lantern, key",
    )
    assert held.header_lines(GameState(scene="x")) == ("items: (none)",)


def test_vars_and_items_combine_on_one_line() -> None:
    addon = StatusLineAddon(vars=("vigor",), items=True)
    state = GameState(scene="x", vars={"vigor": 1}, inventory=["coin"])
    assert addon.header_lines(state) == ("vigor 1   items: coin",)


def test_empty_configuration_contributes_nothing() -> None:
    assert StatusLineAddon().header_lines(GameState(scene="x")) == ()


def test_declared_state_names_what_the_bar_shows() -> None:
    # What keeps the author lint from calling the HUD's own vars and items
    # state that nothing ever observes.
    declared = StatusLineAddon(vars=("vigor", "charis"), items=True).declared_state()
    assert declared.vars == ("vigor", "charis")
    assert declared.inventory is True


def test_declared_state_of_an_unconfigured_bar_is_empty() -> None:
    declared = StatusLineAddon().declared_state()
    assert declared.vars == ()
    assert declared.inventory is False


def test_status_addon_is_not_enabled_by_default() -> None:
    # The engine can't know which vars matter, so the HUD is opt-in only.
    assert not any(isinstance(addon, StatusLineAddon) for addon in default_addons())


def test_from_options_parses_a_meta_declaration() -> None:
    addon = StatusLineAddon.from_options({"vars": ["vigor", "charis"], "items": True})
    state = GameState(scene="x", vars={"vigor": 2}, inventory=["coin"])
    assert addon.header_lines(state) == ("vigor 2   charis 0   items: coin",)


def test_from_options_defaults_to_no_vars_no_items() -> None:
    assert StatusLineAddon.from_options({}).header_lines(GameState(scene="x")) == ()


def test_from_options_rejects_unknown_options() -> None:
    with pytest.raises(ContentError, match="unknown option\\(s\\): 'hp'"):
        StatusLineAddon.from_options({"hp": 3})


def test_from_options_rejects_non_string_vars() -> None:
    with pytest.raises(ContentError, match="'vars' must be a list of strings"):
        StatusLineAddon.from_options({"vars": ["ok", 7]})


def test_from_options_rejects_non_bool_items() -> None:
    with pytest.raises(ContentError, match="'items' must be true or false"):
        StatusLineAddon.from_options({"items": "yes"})


def test_status_bar_appears_in_play_and_updates() -> None:
    story = Story(
        title="Quest",
        start="start",
        scenes={
            "start": Scene(
                "start",
                "A road.",
                (
                    Choice(
                        "Train",
                        "start",
                        effect=Effect(var_ops=(VarOp("vigor", "set", 5),)),
                    ),
                ),
            ),
        },
        art={},
    )
    inputs = iter(["1", "quit"])
    buf = io.StringIO()
    game = Game(
        story,
        renderer=Renderer(buf, color=False, clear=False),
        read_line=lambda _p: next(inputs),
        addons=[StatusLineAddon(vars=("vigor",))],
    )
    game.run()
    out = buf.getvalue()
    assert "vigor 0" in out  # first render, before training
    assert "vigor 5" in out  # after the effect bumped it
