"""Playthrough tests for the bundled demo story: its endings stay reachable.

That the demo loads and validates clean is asserted once, for every shipped
story at once, in test_shipped_content.py; what is left here is the part only
the demo can say -- that driving the real loop down a named path still lands on
the ending that path is meant to reach.
"""

from __future__ import annotations

import io

from nanorpg.engine.game import Game
from nanorpg.engine.loader import bundled_demo_path, load_story
from nanorpg.engine.renderer import Renderer


def _play(inputs: list[str]) -> Game:
    story = load_story(bundled_demo_path())
    feed = iter(inputs)
    game = Game(
        story,
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
    )
    game.run()
    return game


def test_demo_road_ending_is_reachable_immediately() -> None:
    # At the door, "wander on down the road" is the third choice.
    game = _play(["3"])
    assert game.state.scene == "ending_road"


def test_demo_gift_unlocks_cellar_ending() -> None:
    # take cake, knock, offer cake, take lantern, follow humming to the cellar.
    game = _play(["1", "1", "1", "1", "1"])
    assert game.state.scene == "cellar"
    assert "lantern" in game.state.inventory
    assert "befriended" in game.state.flags


def test_demo_hearth_ending_without_the_gift() -> None:
    # knock (skip cake), take lantern, then the only remaining choice is the chair.
    game = _play(["2", "1", "1"])
    assert game.state.scene == "ending_hearth"
    assert "befriended" not in game.state.flags
