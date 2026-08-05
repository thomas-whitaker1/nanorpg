"""Playthrough test for the bundled 'The Olive Crown' story.

That it loads, validates, and analyzes clean is asserted for every shipped story
at once in test_shipped_content.py -- and asserted there without pinning a scene
or ending count an author would have to keep up to date. What belongs here is
the narrative claim that only this story can make.
"""

from __future__ import annotations

import io
from importlib import resources
from pathlib import Path

from nanorpg.engine.game import Game
from nanorpg.engine.loader import load_story
from nanorpg.engine.renderer import Renderer


def _olympiad_path() -> Path:
    return Path(str(resources.files("nanorpg").joinpath("content", "olympiad")))


def _play(inputs: list[str]) -> Game:
    story = load_story(_olympiad_path())
    feed = iter(inputs)
    game = Game(
        story,
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
    )
    game.run()
    return game


def test_olympiad_first_choice_path_wins_the_pious_crown() -> None:
    # Taking the first available choice at every prompt drives a devout,
    # mentored sprinter to the olive crown and the pious ending.
    game = _play(["1"] * 60)
    assert game.state.scene == "end_pious"
    assert "won_event" in game.state.flags
    assert "befriended_mentor" in game.state.flags
    assert "kotinos" in game.state.inventory
