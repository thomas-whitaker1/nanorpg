"""The counting condition: "count": {"flags": [...], "items": [...], "gte": N}."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import analyze_story, lint_story
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.models import (
    Choice,
    Condition,
    ContentError,
    CountCheck,
    Effect,
    InitialState,
    Scene,
    Story,
    VarCheck,
    VarOp,
)
from nanorpg.engine.state import GameState, counted, evaluate
from nanorpg_mcp import playtest, server, tools

CLUES = ("clue_a", "clue_b", "clue_c")


def two_of_three() -> Condition:
    return Condition.from_dict({"count": {"flags": list(CLUES), "gte": 2}})


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_a_count_parses_names_and_every_comparison() -> None:
    condition = Condition.from_dict(
        {"count": {"flags": ["a"], "items": ["gem"], "lte": 2, "gte": 1}}
    )
    assert condition.count == CountCheck(
        flags=("a",), items=("gem",), ops=(("gte", 1), ("lte", 2))
    )


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"gte": 2}, r"needs 'flags' or 'items' to count"),
        ({"flags": ["a"]}, r'needs a comparison, e.g. "gte": 2'),
        ({"flags": ["a"], "atleast": 2}, r"unknown field\(s\): 'atleast'"),
        ({"flags": ["a"], "gte": "2"}, r"'count' 'gte' must be a number"),
        ({"flags": "a", "gte": 1}, r"'count' 'flags' must be a list of strings"),
        ([], r"condition 'count' must be an object"),
    ],
)
def test_a_bad_count_names_the_problem(raw: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        Condition.from_dict({"count": raw})


# --------------------------------------------------------------------------- #
# Evaluation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("flags", "passes"),
    [
        (set(), False),
        ({"clue_a"}, False),
        ({"clue_a", "clue_c"}, True),
        (set(CLUES), True),
    ],
)
def test_at_least_two_of_three(flags: set[str], passes: bool) -> None:
    assert evaluate(two_of_three(), GameState(flags=flags)) is passes


def test_items_and_flags_count_together_and_ranges_bound_both_ends() -> None:
    exactly_one = Condition.from_dict(
        {"count": {"flags": ["lit"], "items": ["gem"], "gte": 1, "lte": 1}}
    )
    assert evaluate(exactly_one, GameState(inventory=["gem"]))
    assert evaluate(exactly_one, GameState(flags={"lit"}))
    assert not evaluate(exactly_one, GameState(flags={"lit"}, inventory=["gem"]))
    assert not evaluate(exactly_one, GameState())


def test_counted_counts_only_the_named_ones() -> None:
    check = CountCheck(flags=("a", "b"), items=("gem",), ops=(("gte", 1),))
    state = GameState(flags={"a", "z"}, inventory=["gem", "rock"])
    assert counted(check, state) == 2


# --------------------------------------------------------------------------- #
# The rest of the engine
# --------------------------------------------------------------------------- #


def interview_story() -> Story:
    """Collect clues once each; accuse only with two of them."""
    hub = Scene(
        "hub",
        "The parlour.",
        (
            *(
                Choice(
                    f"ask {c}", "hub", effect=Effect(set_flags=((c, True),)), once=True
                )
                for c in CLUES
            ),
            Choice("accuse", "solved", condition=two_of_three()),
        ),
    )
    return Story(
        title="T",
        start="hub",
        scenes={"hub": hub, "solved": Scene("solved", "Solved.")},
        art={},
    )


def test_the_bundle_round_trips_a_count() -> None:
    story = interview_story()
    data = bundle_story(story)
    assert data["scenes"]["hub"]["choices"][3]["if"] == {
        "count": {"flags": list(CLUES), "gte": 2}
    }
    assert parse_bundle(data).scenes["hub"] == story.scenes["hub"]


def test_items_in_a_count_round_trip_too() -> None:
    condition = Condition.from_dict({"count": {"items": ["gem"], "eq": 1}})
    story = Story(
        title="T",
        start="a",
        scenes={"a": Scene("a", "A", (Choice("go", "a", condition=condition),))},
        art={},
    )
    assert parse_bundle(bundle_story(story)).scenes["a"].choices[0].condition == (
        condition
    )


def test_the_check_and_the_lint_read_counted_flags() -> None:
    report = analyze_story(interview_story())
    assert report.endings == frozenset({"solved"})
    assert len(report.routes["solved"]) == 3  # two clues, then the accusation
    # Every clue is read by the count, so none is write-only.
    assert not [f for f in lint_story(interview_story()) if f.code == "write-only-flag"]


def test_a_counted_item_nothing_grants_makes_the_count_impossible() -> None:
    gem = Condition.from_dict({"count": {"items": ["gem"], "gte": 1}})
    story = Story(
        title="T",
        start="a",
        scenes={
            "a": Scene("a", "A", (Choice("go", "b", condition=gem), Choice("x", "b"))),
            "b": Scene("b", "B"),
        },
        art={},
    )
    codes = [f.code for f in analyze_story(story).findings]
    # The specific cause replaces the generic one: never both.
    assert "unsatisfiable-count" in codes
    assert "dead-choice" not in codes


# --------------------------------------------------------------------------- #
# Warnings for a count that can never reach its threshold
# --------------------------------------------------------------------------- #


def clue_hub(*, patience: int, needs: int, settable: tuple[str, ...] = CLUES) -> Story:
    """Interview suspects (each costs 1 patience); accuse with enough clues."""
    interviews = tuple(
        Choice(
            f"ask {clue}",
            "hub",
            effect=Effect(
                set_flags=((clue, clue in settable),),
                var_ops=(VarOp("patience", "inc", -1),),
            ),
            condition=Condition(var_checks=(VarCheck("patience", "gt", 0),)),
            once=True,
        )
        for clue in CLUES
    )
    accuse = Choice(
        "accuse",
        "solved",
        condition=Condition.from_dict({"count": {"flags": list(CLUES), "gte": needs}}),
    )
    hub = Scene("hub", "The parlour.", (*interviews, accuse, Choice("leave", "gone")))
    return Story(
        title="T",
        start="hub",
        scenes={
            "hub": hub,
            "solved": Scene("solved", "Solved."),
            "gone": Scene("gone", "Gone."),
        },
        art={},
        initial=InitialState(vars=(("patience", patience),)),
    )


def codes_of(story: Story) -> list[str]:
    return [f.code for f in analyze_story(story).findings]


def test_a_count_needing_more_than_can_ever_be_set_is_linted() -> None:
    story = clue_hub(patience=3, needs=2, settable=("clue_a",))
    (finding,) = [f for f in lint_story(story) if f.code == "unsatisfiable-count"]
    assert (finding.scene, finding.choice) == ("hub", 3)
    assert finding.message == (
        "scene 'hub' choice 3 counts [clue_a, clue_b, clue_c] gte 2, but at most "
        "1 of them can ever be set or held -- the gate can never open"
    )


def test_starting_state_counts_toward_what_can_be_set() -> None:
    story = clue_hub(patience=3, needs=2, settable=("clue_a",))
    story = Story(
        title=story.title,
        start=story.start,
        scenes=story.scenes,
        art=story.art,
        initial=InitialState(flags=("clue_b",), vars=(("patience", 3),)),
    )
    assert "unsatisfiable-count" not in codes_of(story)


def test_a_count_the_player_never_gathers_in_time_is_out_of_reach() -> None:
    # Patience allows two interviews; the accusation needs all three clues.
    findings = analyze_story(clue_hub(patience=2, needs=3)).findings
    (finding,) = [f for f in findings if f.code == "count-out-of-reach"]
    assert (finding.scene, finding.choice) == ("hub", 3)
    assert "whenever the player is here the count is only 0, 1, 2" in finding.message
    assert not [f for f in findings if f.code in {"dead-choice", "unsatisfiable-count"}]


def test_a_count_within_reach_raises_nothing() -> None:
    assert not {"count-out-of-reach", "unsatisfiable-count", "dead-choice"} & set(
        codes_of(clue_hub(patience=3, needs=3))
    )


def test_a_choice_shut_by_another_part_of_its_gate_stays_a_dead_choice() -> None:
    # The count is reached (2 of 3), but a var no effect raises keeps it shut.
    story = clue_hub(patience=3, needs=2)
    accuse = story.scenes["hub"].choices[3]
    gate = Condition.from_dict(
        {"count": {"flags": list(CLUES), "gte": 2}, "vars": {"patience": {"gt": 5}}}
    )
    scenes = dict(story.scenes)
    choices = list(story.scenes["hub"].choices)
    choices[3] = Choice(accuse.label, accuse.goto, condition=gate)
    scenes["hub"] = Scene("hub", "The parlour.", tuple(choices))
    shut = Story(title="T", start="hub", scenes=scenes, art={}, initial=story.initial)
    codes = codes_of(shut)
    assert "dead-choice" in codes
    assert "count-out-of-reach" not in codes


def test_a_truncated_walk_claims_nothing_about_counts() -> None:
    report = analyze_story(clue_hub(patience=2, needs=3), max_states=2)
    assert report.truncated
    assert "count-out-of-reach" not in [f.code for f in report.findings]


def test_a_count_in_a_scene_play_never_reaches_is_left_to_the_ghost_check() -> None:
    story = clue_hub(patience=2, needs=3)
    scenes = dict(story.scenes)
    scenes["hub"] = Scene(
        "hub",
        "The parlour.",
        (*story.scenes["hub"].choices[:3], Choice("leave", "gone")),
    )
    scenes["attic"] = Scene("attic", "Attic.", (story.scenes["hub"].choices[3],))
    orphaned = Story(
        title="T", start="hub", scenes=scenes, art={}, initial=story.initial
    )
    assert "count-out-of-reach" not in codes_of(orphaned)


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #


def test_play_path_explains_a_count_that_falls_short() -> None:
    hub = interview_story().scenes["hub"]
    reasons = playtest.unmet(hub, 3, GameState(scene="hub", flags={"clue_b"}))
    assert reasons == ["needs a count of [clue_a, clue_b, clue_c] gte 2 (it is 1)"]


def test_write_scene_takes_a_count_through_the_schema(tmp_path: Path) -> None:
    root = tmp_path / "s"
    tools.new_story(str(root), template="blank", start="hub")
    arguments = {
        "path": str(root),
        "scene_id": "hub",
        "text": "The parlour.",
        "choices": [
            {
                "label": "Accuse",
                "goto": "hub",
                "if": {"count": {"flags": ["clue_a", "clue_b"], "gte": 2}},
            }
        ],
    }
    result = asyncio.run(server.build_server().call_tool("write_scene", arguments))
    assert result.is_error is False
    written = json.loads((root / "scenes" / "story.json").read_text("utf-8"))
    assert written["hub"]["choices"][0]["if"]["count"]["gte"] == 2


def test_the_overview_lists_counted_names_as_read(tmp_path: Path) -> None:
    root = tmp_path / "s"
    tools.new_story(str(root), template="blank", start="hub")
    tools.write_scene(
        str(root),
        "hub",
        "Hub.",
        choices=[
            {
                "label": "go",
                "goto": "hub",
                "if": {"count": {"flags": ["f"], "items": ["gem"], "gte": 1}},
            }
        ],
    )
    state = tools.story_overview(str(root))["state"]
    assert state["flags"] == [{"name": "f", "set_by": [], "read_by": ["hub#0"]}]
    assert state["items"] == [{"name": "gem", "set_by": [], "read_by": ["hub#0"]}]
