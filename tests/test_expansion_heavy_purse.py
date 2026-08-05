"""Tests for the 'The Heavy Purse' --with expansion for The Olive Crown.

These exercise the modular-expansion seam end to end against real content: the
expansion is loaded and folded onto the bundled olympiad story exactly as the
CLI does it, and the graft is then inspected and played through to the new
tainted-victory ending. That the merged whole validates and analyzes clean --
including that its economy stays inside the walk budget -- is asserted for every
expansion at once in test_shipped_content.py, so it is not repeated here.
"""

from __future__ import annotations

import io
from importlib import resources
from pathlib import Path

from nanorpg.engine.game import Game
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import Story
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
)


def _olympiad_path() -> Path:
    return Path(str(resources.files("nanorpg").joinpath("content", "olympiad")))


def _heavy_purse_path() -> Path:
    # The expansion is a repo example (not packaged); it lives beside src/.
    return Path(__file__).resolve().parents[1] / "expansions" / "olympiad-heavy-purse"


def _merged() -> Story:
    base = load_story(_olympiad_path())
    expansion = load_story(_heavy_purse_path())
    return merge_stories(base, expansion)


def test_heavy_purse_grafts_onto_three_base_scenes() -> None:
    story = _merged()

    # Each hook appends a single choice after the base ones, so base indices and
    # `once` keys are never disturbed.
    a2_diet = story.scenes["a2_diet"]
    assert len(a2_diet.choices) == 3
    assert a2_diet.choices[2].goto == "purse_corinth"

    offerings = story.scenes["a4_d1_offerings"]
    assert len(offerings.choices) == 3
    assert offerings.choices[2].goto == "a4_d2_dawn"

    win = story.scenes["a5_win_branch"]
    assert len(win.choices) == 3
    assert win.choices[2].goto == "end_bought_crown"


def test_sponsorship_funds_the_base_bribe_and_marks_a_soft_debt() -> None:
    story = _merged()
    state = GameState(scene="a2_diet")

    # Take the fixer detour (the appended choice at index 2).
    a2_diet = story.scenes["a2_diet"]
    commit_choice(a2_diet, 2, state)
    state.scene = a2_diet.choices[2].goto
    assert state.scene == "purse_corinth"

    # His retainer (index 0) grants silver and sets the debt, but -- by design,
    # to keep the charis fold intact -- never touches charis, then rejoins the
    # spine at the base bribe scene.
    hub = story.scenes["purse_corinth"]
    commit_choice(hub, 0, state)
    state.scene = hub.choices[0].goto
    assert state.scene == "a2_bribe"
    assert state.vars["silver"] == 2
    assert "fixer_debt" in state.flags
    assert "charis" not in state.vars

    # That silver is exactly enough to take the base's own bribe (silver gte 2),
    # which is what sets took_bribe -- the rope the fixer hands you.
    bribe = story.scenes["a2_bribe"]
    assert len(available_choices(bribe, state)) == 2  # the bribe option is unlocked


def test_dice_table_is_a_deterministic_choice_not_a_wager() -> None:
    story = _merged()
    state = GameState(scene="purse_corinth", vars={"silver": 1})

    # The dice option is gated on having a stake; with one piece it is open.
    hub = story.scenes["purse_corinth"]
    assert len(available_choices(hub, state)) == 3
    commit_choice(hub, 1, state)
    state.scene = hub.choices[1].goto
    assert state.scene == "purse_dice"

    # Playing fair against shaved bones (index 0) loses the stake, deterministically.
    dice = story.scenes["purse_dice"]
    commit_choice(dice, 0, state)
    state.scene = dice.choices[0].goto
    assert state.scene == "a2_bribe"
    assert state.vars["silver"] == 0


def test_tainted_silver_buys_no_favour_at_the_altar() -> None:
    story = _merged()
    offerings = story.scenes["a4_d1_offerings"]

    # Without the fixer's debt, the appended option is hidden: only the base two.
    clean = GameState(scene="a4_d1_offerings", vars={"silver": 3})
    assert len(available_choices(offerings, clean)) == 2

    # With his debt and silver to burn, the option appears and spends silver but
    # -- unlike the base generous offering (+2 charis) -- earns no charis at all.
    debtor = GameState(
        scene="a4_d1_offerings", flags={"fixer_debt"}, vars={"silver": 3}
    )
    shown = available_choices(offerings, debtor)
    assert len(shown) == 3
    commit_choice(offerings, 2, debtor)
    assert debtor.vars["silver"] == 1
    assert "charis" not in debtor.vars


def test_play_through_to_the_bought_crown() -> None:
    # A run that takes the fixer's retainer, bribes with it, wins the event, and
    # comes home a crowned cheat reaches the new tainted ending -- driven through
    # the real loop and input parser, not by poking state directly.
    story = _merged()
    box: dict[str, Game] = {}

    def reader(_prompt: str) -> str:
        game = box["game"]
        scene = story.scenes[game.state.scene]
        shown = available_choices(scene, game.state)
        # An ending re-prompts until the player leaves; quit there so the loop
        # returns, exactly as the fixed feeds in the other playthrough tests do.
        if not shown:
            return "quit"
        for position, (_index, choice) in enumerate(shown, start=1):
            # Prefer the choices that keep the cheat's arc alive: meet the fixer,
            # take the bribe, and -- at the homecoming -- the bought crown.
            if choice.goto in {"purse_corinth", "end_bought_crown"}:
                return str(position)
            if (
                choice.effect is not None
                and ("took_bribe", True) in choice.effect.set_flags
            ):
                return str(position)
        return "1"

    game = Game(
        story,
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        read_line=reader,
    )
    box["game"] = game
    game.run()

    assert game.state.scene == "end_bought_crown"
    assert "took_bribe" in game.state.flags
    assert "won_event" in game.state.flags
    assert "fixer_debt" in game.state.flags
