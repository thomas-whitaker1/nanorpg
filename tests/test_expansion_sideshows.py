"""Tests for the 'Sideshows of Olympia' --with expansion for The Olive Crown.

These exercise the modular-expansion seam end to end against real content: the
expansion is loaded and folded onto the bundled olympiad story exactly as the
CLI does it, and the graft is then inspected and played. That the merged whole
validates and analyzes clean is asserted for every expansion at once in
test_shipped_content.py, so it is not repeated here.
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


def _sideshows_path() -> Path:
    # The expansion is a repo example (not packaged); it lives beside src/.
    return Path(__file__).resolve().parents[1] / "expansions" / "olympiad-sideshows"


def _merged() -> Story:
    base = load_story(_olympiad_path())
    expansion = load_story(_sideshows_path())
    return merge_stories(base, expansion)


def test_sideshows_grafts_a_detour_onto_the_first_festival_day() -> None:
    story = _merged()

    # The base 'a4_d1' scene gains the expansion's wander choice, appended after
    # the base one (so the base choice keeps index 0).
    a4_d1 = story.scenes["a4_d1"]
    assert len(a4_d1.choices) == 2
    assert a4_d1.choices[1].goto == "side_hub"


def test_sideshows_vignette_runs_and_rejoins_the_spine() -> None:
    story = _merged()
    state = GameState(scene="a4_d1")

    # Take the wander detour (the appended choice at index 1).
    a4_d1 = story.scenes["a4_d1"]
    commit_choice(a4_d1, 1, state)
    state.scene = a4_d1.choices[1].goto
    assert state.scene == "side_hub"

    # Spend the hour before the sacred olive tree (the first hub option)...
    hub = story.scenes["side_hub"]
    assert len(available_choices(hub, state)) == 5  # four wonders + skip
    commit_choice(hub, 0, state)
    state.scene = hub.choices[0].goto
    assert state.scene == "side_olive"

    # ...then turn away, which grants flavor arete and rejoins the spine
    # exactly where the base would have gone (the eligibility check).
    vignette = story.scenes["side_olive"]
    commit_choice(vignette, 0, state)
    state.scene = vignette.choices[0].goto
    assert state.scene == "a4_d1_eligibility"
    assert state.vars["arete"] == 1


def test_base_path_is_unchanged_by_the_expansion() -> None:
    # Taking the first choice at every prompt still reaches the pious crown --
    # the base 'a4_d1' choice stays at index 1, so the detour is purely additive.
    story = _merged()
    feed = iter(["1"] * 60)
    game = Game(
        story,
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
    )
    game.run()
    assert game.state.scene == "end_pious"
    assert "won_event" in game.state.flags
