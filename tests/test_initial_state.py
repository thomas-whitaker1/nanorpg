"""A story's declared starting state (meta.json "initial"), end to end."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.extensions import RESET, CommandContext, StatusLineAddon
from nanorpg.engine.game import Game
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import (
    Choice,
    Condition,
    ContentError,
    InitialState,
    Scene,
    Story,
    VarCheck,
)
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import GameState, start_state


def gated_story(initial: InitialState) -> Story:
    """A door that opens only with 5 gold and the key -- or not at all."""
    gate = Condition(items=("key",), var_checks=(VarCheck("gold", "gte", 5),))
    return Story(
        title="T",
        start="a",
        scenes={
            "a": Scene("a", "A", (Choice("open", "b", condition=gate),)),
            "b": Scene("b", "B"),
        },
        art={},
        initial=initial,
    )


RICH = InitialState(flags=("brave",), items=("key",), vars=(("gold", 5),))


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_initial_parses_and_round_trips_to_its_json_shape() -> None:
    raw = {"flags": ["brave"], "items": ["key"], "vars": {"gold": 5}}
    parsed = InitialState.from_dict(raw)
    assert parsed == RICH
    assert parsed.to_dict() == raw
    assert parsed.names() == {"brave", "key", "gold"}
    assert InitialState().to_dict() == {}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], r"'initial' must be an object \(got a list\)"),
        ({"flagz": []}, r"did you mean 'flags'"),
        ({"flags": ["a", "a"]}, r"'flags' lists 'a' more than once"),
        ({"items": ["k", "k"]}, r"'items' lists 'k' more than once"),
        ({"vars": {"gold": "5"}}, r"var 'gold' must be a number"),
        ({"vars": {"gold": float("nan")}}, r"must be a finite number"),
        ({"vars": {"gé": 1}}, r"var name contains a non-ASCII"),
    ],
)
def test_a_bad_initial_block_names_the_problem(raw: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        InitialState.from_dict(raw)


def test_meta_json_carries_it(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text('{"a": {"text": "A"}}', "utf-8")
    meta = {"title": "T", "start": "a", "initial": {"vars": {"gold": 5}}}
    (tmp_path / "meta.json").write_text(json.dumps(meta), "utf-8")
    assert load_story(tmp_path).initial == InitialState(vars=(("gold", 5),))


def test_a_bundle_carries_it_and_omits_it_when_empty() -> None:
    story = gated_story(RICH)
    data = bundle_story(story)
    assert data["initial"] == RICH.to_dict()
    assert parse_bundle(data).initial == RICH
    assert "initial" not in bundle_story(gated_story(InitialState()))


def test_a_bad_bundle_initial_is_named_as_the_bundle_s() -> None:
    data = bundle_story(gated_story(InitialState()))
    data["initial"] = {"vars": {"gold": True}}
    with pytest.raises(ContentError, match=r"story bundle 'initial' var 'gold'"):
        parse_bundle(data)


# --------------------------------------------------------------------------- #
# Expansions add starting state; they never change the base's
# --------------------------------------------------------------------------- #


def test_a_pack_adds_starting_state_of_its_own() -> None:
    base = gated_story(InitialState(vars=(("gold", 5),)))
    pack = gated_story(InitialState(flags=("met",), vars=(("herbs", 2),)))
    merged = merge_stories(base, pack)
    assert merged.initial == InitialState(
        flags=("met",), vars=(("gold", 5), ("herbs", 2))
    )


def test_a_pack_may_not_change_the_base_starting_state() -> None:
    base = gated_story(InitialState(vars=(("gold", 5),), items=("key",)))
    pack = gated_story(InitialState(vars=(("gold", 9),), items=("key",)))
    with pytest.raises(
        ContentError, match=r"redeclares the starting state of 'gold', 'key'"
    ):
        merge_stories(base, pack)


# --------------------------------------------------------------------------- #
# Every fresh state is built from it
# --------------------------------------------------------------------------- #


def test_start_state_is_the_declared_one_at_the_start_scene() -> None:
    state = start_state(gated_story(RICH))
    assert state == GameState(
        scene="a", flags={"brave"}, inventory=["key"], vars={"gold": 5}
    )


def test_start_state_hands_out_fresh_containers() -> None:
    story = gated_story(RICH)
    first = start_state(story)
    first.vars["gold"] = 0
    first.inventory.clear()
    assert start_state(story).vars == {"gold": 5}
    assert start_state(story).inventory == ["key"]


def test_a_new_game_starts_with_it() -> None:
    out = io.StringIO()
    game = Game(
        gated_story(RICH),
        renderer=Renderer(out, color=False, clear=False),
        read_line=lambda _prompt: "quit",
        commands=[],
        addons=[StatusLineAddon(vars=("gold",), items=True)],
    )
    game.run()
    assert "gold 5   items: key" in out.getvalue()
    assert "1) open" in out.getvalue()  # the gate is open from the start


def test_reset_returns_to_it_not_to_nothing() -> None:
    story = gated_story(RICH)
    ctx = CommandContext(
        story=story,
        save_path=Path("unused.nanosave"),
        state=GameState(scene="b"),
        commands=(RESET,),
    )
    RESET.run(ctx)
    assert ctx.state == start_state(story)


def test_the_check_walks_from_it() -> None:
    assert analyze_story(gated_story(RICH)).endings == frozenset({"b"})
    # Without the starting state the door never opens: no ending is reachable.
    assert analyze_story(gated_story(InitialState())).endings == frozenset()


def test_the_lint_counts_it_as_written() -> None:
    from nanorpg.engine.analysis import lint_story

    codes = {finding.code for finding in lint_story(gated_story(RICH))}
    # gold is given a value and key is held: neither gate is unsatisfiable.
    assert "unsatisfiable-var-gate" not in codes
    # brave is set from the start but nothing reads it.
    assert "write-only-flag" in codes
