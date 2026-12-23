"""The status-line addon: HUD formatting and its opt-in contract."""

from __future__ import annotations

import io

import pytest

from nanorpg.engine.extensions import StatusLineAddon, default_addons
from nanorpg.engine.game import Game
from nanorpg.engine.models import Choice, ContentError, Effect, Scene, Story, VarOp
from nanorpg.engine.renderer import TEXT_WIDTH, Renderer
from nanorpg.engine.state import GameState


def test_vars_are_shown_with_missing_reading_as_zero() -> None:
    addon = StatusLineAddon(vars=("vigor", "charis", "silver"))
    state = GameState(scene="x", vars={"vigor": 3, "charis": 2})
    assert addon.header_lines(state) == ("vigor 3   charis 2   silver 0",)


def test_var_values_drop_trailing_zero_but_keep_fractions() -> None:
    addon = StatusLineAddon(vars=("hp", "rate"))
    state = GameState(scene="x", vars={"hp": 5.0, "rate": 2.5})
    assert addon.header_lines(state) == ("hp 5   rate 2.5",)


def test_whole_numbers_print_in_full_not_in_g_notation() -> None:
    addon = StatusLineAddon(vars=("gold", "big", "huge", "vast"), width=100)
    state = GameState(
        scene="x",
        vars={"gold": 1234567.0, "big": 10**30, "huge": 2.0**60, "vast": 1e300},
    )
    # An int is exact at any size; a float past 2**53 no longer is, so it keeps
    # g notation rather than printing digits it does not actually hold.
    assert addon.header_lines(state) == (
        f"gold 1234567   big {10**30}   huge 1.15292e+18   vast 1e+300",
    )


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


def test_a_long_bar_wraps_between_items_at_the_text_width() -> None:
    # Six labelled vars and a flag reach 81 columns on one line; the bar breaks
    # only between items, so no label is ever parted from its value.
    labels = {f"v{n}": f"label number {n}" for n in range(6)}
    addon = StatusLineAddon(vars=tuple(labels.items()), flags=(("sworn", "Sworn"),))
    state = GameState(scene="x", vars={"v0": 10, "v5": 7}, flags={"sworn"})
    lines = addon.header_lines(state)
    assert lines == (
        "label number 0 10   label number 1 0   label number 2 0",
        "label number 3 0   label number 4 0   label number 5 7   Sworn",
    )
    assert all(len(line) <= TEXT_WIDTH for line in lines)


def test_an_item_wider_than_the_line_stands_alone_unbroken() -> None:
    addon = StatusLineAddon(vars=(("a", "x" * 30), "b"), items=True, width=20)
    state = GameState(scene="x", inventory=["key"])
    assert addon.header_lines(state) == ("x" * 30 + " 0", "b 0   items: key")


def test_a_wrapped_bar_renders_each_line_with_the_margin() -> None:
    addon = StatusLineAddon(vars=("vigor", "charis", "silver"), width=20)
    out = io.StringIO()
    scene = Scene(id="x", text="Hello.")
    Renderer(out, color=False, clear=False).render_scene(
        "T", scene, None, [], header_lines=addon.header_lines(GameState(scene="x"))
    )
    assert "\n  vigor 0   charis 0\n  silver 0\n" in out.getvalue()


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
    assert declared.flags == ()


# --------------------------------------------------------------------------- #
# Flags
# --------------------------------------------------------------------------- #


def test_only_set_flags_show_by_label_in_declaration_order() -> None:
    addon = StatusLineAddon.from_options(
        {
            "vars": ["patience"],
            "flags": {"clue_cook": "cook's alibi", "clue_nephew": "torn letter"},
            "items": True,
        }
    )
    state = GameState(scene="x", flags={"clue_nephew", "clue_cook", "other"})
    assert addon.header_lines(state) == (
        "patience 0   cook's alibi, torn letter   items: (none)",
    )
    assert addon.declared_state().flags == ("clue_cook", "clue_nephew")


def test_a_flag_list_shows_names_and_nothing_while_none_is_set() -> None:
    addon = StatusLineAddon.from_options({"flags": ["has_map", "met_witch"]})
    assert addon.header_lines(GameState(scene="x")) == ()
    assert addon.header_lines(GameState(scene="x", flags={"met_witch"})) == (
        "met_witch",
    )


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        ("has_map", r"'flags' \(a list or an object\) must be a list of strings"),
        ({"has_map": 1}, r"'flags' 'has_map' must be a string"),
        ({"m\u00e4p": "map"}, r"'flags' name contains a non-ASCII"),
    ],
)
def test_bad_flag_options_are_refused(flags: object, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        StatusLineAddon.from_options({"flags": flags})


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
    wanted = r"'vars' \(a list or an object\) must be a list of strings"
    with pytest.raises(ContentError, match=wanted):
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


def test_vars_take_labels_like_flags() -> None:
    addon = StatusLineAddon.from_options(
        {"vars": {"patience": "Patience", "gold": "Gold"}, "flags": ["met"]}
    )
    state = GameState(scene="x", vars={"patience": 2}, flags={"met"})
    assert addon.header_lines(state) == ("Patience 2   Gold 0   met",)
    # The lint still sees the var *names* as displayed.
    assert addon.declared_state().vars == ("patience", "gold")


def test_a_bad_var_label_is_refused() -> None:
    with pytest.raises(ContentError, match=r"'vars' 'gold' must be a string"):
        StatusLineAddon.from_options({"vars": {"gold": 5}})
