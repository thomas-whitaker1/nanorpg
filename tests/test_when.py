"""`when` on a choice: a second gate, ANDed with `if`, that always hides.

Covers the whole surface of the field: parsing, what play offers, the locked
addon, the walk and the lint, export, the graph, and the MCP readers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import analyze_story, lint_story, walk_states
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.extensions.locked import LockedHintsAddon
from nanorpg.engine.graph import to_dot
from nanorpg.engine.models import (
    Choice,
    Condition,
    ContentError,
    CountCheck,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)
from nanorpg.engine.state import GameState, available_choices
from nanorpg_mcp import playtest, reading

#: A council seat: in season only in year 4, and earned with renown 3.
_SEASON = Condition(var_checks=(VarCheck("year", "eq", 4),))
_EARNED = Condition(var_checks=(VarCheck("renown", "gte", 3),))
_PETITION = Choice(
    "Petition the council",
    "seat",
    condition=_EARNED,
    when=_SEASON,
    locked="The council will not hear you.",
)


def _hall() -> Scene:
    return Scene("hall", "The hall.", (Choice("Leave", "hall"), _PETITION))


def _story(scenes: dict[str, Scene], start: str = "a") -> Story:
    return Story("T", start, scenes, {})


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_when_parses_with_the_condition_grammar() -> None:
    choice = Choice.from_dict(
        {"label": "go", "goto": "x", "when": {"all": ["dawn"]}, "if": {"any": ["k"]}}
    )
    assert choice.when == Condition(all_flags=("dawn",))
    assert choice.condition == Condition(any_flags=("k",))
    assert choice.gates == (choice.when, choice.condition)


def test_a_choice_without_when_has_only_its_if_as_a_gate() -> None:
    assert Choice("go", "x").gates == ()
    assert Choice("go", "x", condition=_EARNED).gates == (_EARNED,)


def test_a_bad_when_is_refused_like_a_bad_if() -> None:
    with pytest.raises(ContentError, match="unknown field"):
        Choice.from_dict({"label": "go", "goto": "x", "when": {"al": ["a"]}})


# --------------------------------------------------------------------------- #
# Play: both gates must pass; a failing `when` is never teased
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("year", "renown", "offered", "teased"),
    [
        (3, 5, False, False),  # out of season: hidden, even though earned
        (4, 1, False, True),  # in season, not earned: teased
        (4, 3, True, False),  # in season and earned: offered
    ],
)
def test_when_hides_where_if_teases(
    year: int, renown: int, offered: bool, teased: bool
) -> None:
    state = GameState(scene="hall", vars={"year": year, "renown": renown})
    scene = _hall()
    assert (1 in {i for i, _c in available_choices(scene, state)}) is offered
    notes = LockedHintsAddon().choice_notes(scene, state)
    assert (notes == ["The council will not hear you."]) is teased


# --------------------------------------------------------------------------- #
# The walk and the lint
# --------------------------------------------------------------------------- #


def test_a_when_that_never_holds_makes_a_dead_choice() -> None:
    scenes = {
        "a": Scene(
            "a",
            "A",
            (
                Choice("go", "end"),
                Choice("never", "end", when=Condition(all_flags=("x",))),
            ),
        ),
        "end": Scene("end", "End."),
    }
    report = analyze_story(_story(scenes))
    assert [(f.code, f.choice) for f in report.findings if f.code == "dead-choice"] == [
        ("dead-choice", 1)
    ]


def test_the_walk_takes_a_choice_once_its_when_opens() -> None:
    scenes = {
        "a": Scene(
            "a",
            "A",
            (
                Choice("wait", "a", effect=Effect(var_ops=(VarOp("year", "inc", 1),))),
                Choice(
                    "act",
                    "end",
                    when=Condition(var_checks=(VarCheck("year", "gte", 2),)),
                ),
            ),
        ),
        "end": Scene("end", "End."),
    }
    walk = walk_states(_story(scenes))
    assert ("a", 1) in walk.selectable
    assert walk.routes["end"] == (0, 0, 1)


def test_the_lint_reads_when_like_if() -> None:
    # `seen` is read only by a `when`: it is not write-only. `ghost` is read
    # only by a `when` and never set; `year` is compared but never written.
    scenes = {
        "a": Scene(
            "a",
            "A",
            (
                Choice("look", "a", effect=Effect(set_flags=(("seen", True),))),
                Choice(
                    "go",
                    "end",
                    when=Condition(
                        all_flags=("seen",),
                        any_flags=("ghost",),
                        var_checks=(VarCheck("year", "gte", 2),),
                        count=CountCheck(("seen",), (), (("gte", 2),)),
                    ),
                ),
            ),
        ),
        "end": Scene("end", "End."),
    }
    codes = {f.code for f in lint_story(_story(scenes))}
    assert "write-only-flag" not in codes
    assert {
        "read-never-set-flag",
        "unsatisfiable-var-gate",
        "unsatisfiable-count",
    } <= codes


def test_locked_without_an_if_is_reported_unshowable() -> None:
    scenes = {
        "a": Scene(
            "a",
            "A",
            (
                Choice("go", "a", when=_SEASON, locked="Not yet."),
                _PETITION,
                Choice("end", "a"),
            ),
        ),
    }
    findings = [f for f in lint_story(_story(scenes)) if f.code == "unshowable-locked"]
    assert [(f.scene, f.choice) for f in findings] == [("a", 0)]
    assert "no 'if'" in findings[0].message


# --------------------------------------------------------------------------- #
# Export and the graph
# --------------------------------------------------------------------------- #


def test_when_round_trips_through_a_bundle() -> None:
    story = _story({"hall": _hall(), "seat": Scene("seat", "Seated.")}, "hall")
    bundled = bundle_story(story)
    choice = bundled["scenes"]["hall"]["choices"][1]
    assert list(choice) == ["label", "goto", "when", "if", "locked"]
    assert parse_bundle(bundled) == story


def test_a_when_gated_edge_is_drawn_gated() -> None:
    scenes = {
        "a": Scene("a", "A", (Choice("later", "b", when=_SEASON),)),
        "b": Scene("b", "B"),
    }
    assert '"a" -> "b" [label="later", style=dashed];' in to_dot(_story(scenes))


# --------------------------------------------------------------------------- #
# The MCP readers
# --------------------------------------------------------------------------- #


def test_unmet_tells_a_failing_when_from_a_failing_if() -> None:
    state = GameState(scene="hall", vars={"year": 2})
    assert playtest.unmet(_hall(), 1, state) == [
        "when: needs year eq 4 (it is 2)",
        "needs renown gte 3 (it is 0)",
    ]


def test_choice_line_marks_a_when() -> None:
    assert reading.choice_line(1, _PETITION) == (
        "1: 'Petition the council' -> seat [when, if]"
    )


def _write(root: Path, scenes: dict[str, Any]) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a"}), encoding="utf-8"
    )
    return root


def test_the_overview_lists_a_when_as_a_reader(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "a": {
                "text": "A",
                "choices": [
                    {"label": "go", "goto": "b", "when": {"items": ["map"]}},
                    {
                        "label": "wait",
                        "goto": "a",
                        "effect": {"items": {"add": ["map"]}},
                    },
                ],
            },
            "b": {"text": "B"},
        },
    )
    state = reading.overview(root, [])["state"]
    assert state["items"] == [{"name": "map", "set_by": ["a#1"], "read_by": ["a#0"]}]
