"""play_path: walking a route and showing the player's screen; routes to endings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.models import Choice, Condition, Scene, Story, VarCheck
from nanorpg.engine.state import GameState
from nanorpg_mcp import playtest, tools


def write_story(root: Path, scenes: dict[str, Any], **meta: Any) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "art").mkdir()
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "Gate", "start": "gate", **meta}), encoding="utf-8"
    )
    return str(root)


def gate_story(root: Path, **meta: Any) -> str:
    """A key unlocks a door; walking away ends it at once."""
    return write_story(
        root,
        {
            "gate": {
                "text": "A locked gate.",
                "choices": [
                    {
                        "label": "Take the key",
                        "goto": "gate",
                        "once": True,
                        "effect": {
                            "items": {"add": ["key"]},
                            "vars": {"n": {"inc": 1}},
                            "flags": {"armed": True},
                        },
                    },
                    {
                        "label": "Unlock the door",
                        "goto": "hall",
                        "if": {"items": ["key"]},
                        "locked": "The door is locked.",
                    },
                    {"label": "Walk away", "goto": "away"},
                ],
            },
            "hall": {"text": "A hall. The end."},
            "away": {"text": "You leave. The end."},
        },
        **meta,
    )


def test_no_choices_shows_the_start_scene(tmp_path: Path) -> None:
    result = tools.play_path(gate_story(tmp_path))
    assert result["ok"] is True
    assert result["steps"] == []
    now = result["now"]
    assert now["scene"] == "gate"
    assert now["ending"] is False
    assert now["offered"] == [
        "0: 'Take the key' -> gate [once, effect]",
        "2: 'Walk away' -> away",
    ]
    assert now["not_offered"] == [
        "1: 'Unlock the door' -- needs item(s) key",
    ]
    assert "1) Take the key" in now["screen"]
    assert result["stopped"] is None
    assert result["next_steps"] == [
        "To continue, call play_path with choices=[N] where N is an index from "
        "now.offered."
    ]


def test_a_route_to_an_ending(tmp_path: Path) -> None:
    result = tools.play_path(gate_story(tmp_path), [0, 1])
    first, second = result["steps"]
    assert first["chose"] == "0: 'Take the key' -> gate [once, effect]"
    assert first["offered"] == [0, 2]  # what was on offer when it was chosen
    assert first["changed"] == {
        "flags": {"armed": True},
        "items": {"key": "added"},
        "vars": {"n": 1},
    }
    assert second["scene"] == "gate"
    now = result["now"]
    assert (now["scene"], now["ending"], now["offered"]) == ("hall", True, [])
    assert "~ THE END ~" in now["screen"]
    assert result["next_steps"][0].startswith("This is the ending 'hall'.")


def test_a_taken_once_choice_says_why_it_is_gone(tmp_path: Path) -> None:
    result = tools.play_path(gate_story(tmp_path), [0, 0])
    assert result["stopped"] == (
        "step 2: choice 0 is not on offer in scene 'gate' -- it is a once "
        "choice already taken"
    )
    assert len(result["steps"]) == 1
    assert result["next_steps"][0].startswith("The route stopped early")
    assert "choices=[0, N]" in result["next_steps"][1]


def test_an_index_past_the_scene_says_how_many_there_are(tmp_path: Path) -> None:
    result = tools.play_path(gate_story(tmp_path), [7])
    assert result["stopped"] == (
        "step 1: choice 7 is not on offer in scene 'gate' (it has choices 0-2)"
    )


def test_choices_past_an_ending_are_reported_unused(tmp_path: Path) -> None:
    result = tools.play_path(gate_story(tmp_path), [2, 0, 0])
    assert result["stopped"] == (
        "scene 'away' is an ending, so the last 2 choice(s) were not used"
    )


def test_the_screen_carries_the_story_addons(tmp_path: Path) -> None:
    story = gate_story(
        tmp_path,
        addons=["locked", {"name": "status", "vars": ["n"], "items": True}],
    )
    screen = tools.play_path(story)["now"]["screen"]
    assert "n 0   items: (none)" in screen
    assert "The door is locked." in screen


def test_a_broken_story_cannot_be_played(tmp_path: Path) -> None:
    story = write_story(
        tmp_path, {"gate": {"text": "G", "choices": [{"label": "x", "goto": "z"}]}}
    )
    result = tools.play_path(story)
    assert result["ok"] is False
    assert result["problems"][0]["code"] == "dangling-goto"


def test_unmet_names_every_shut_part_of_a_gate() -> None:
    gate = Condition(
        all_flags=("a", "b"),
        any_flags=("c", "d"),
        none_flags=("e",),
        items=("key",),
        var_checks=(VarCheck("gold", "gte", 5), VarCheck("hp", "gt", 0)),
    )
    scene = Scene("s", "S", (Choice("go", "s", condition=gate),))
    state = GameState(scene="s", flags={"a", "e"}, vars={"gold": 2, "hp": 3})
    assert playtest.unmet(scene, 0, state) == [
        "needs flag(s) b",
        "needs one of flag(s) c, d",
        "flag(s) e must not be set",
        "needs item(s) key",
        "needs gold gte 5 (it is 2)",
    ]


def test_unmet_is_empty_for_an_ungated_choice() -> None:
    scene = Scene("s", "S", (Choice("go", "s"),))
    assert playtest.unmet(scene, 0, GameState(scene="s")) == []


# --------------------------------------------------------------------------- #
# Routes from the full check
# --------------------------------------------------------------------------- #


def test_full_check_gives_a_route_to_every_ending_that_plays_there(
    tmp_path: Path,
) -> None:
    story = gate_story(tmp_path)
    result = tools.check_story(story, depth="full")
    assert result["routes"] == {
        "away": {"choices": [2], "through": ["gate#2"]},
        "hall": {"choices": [0, 1], "through": ["gate#0", "gate#1"]},
    }
    for ending, route in result["routes"].items():
        assert tools.play_path(story, route["choices"])["now"]["scene"] == ending
    assert "play_path" in result["next_steps"][-1]


def test_a_softlock_problem_carries_the_route_that_strands_the_player(
    tmp_path: Path,
) -> None:
    story = write_story(
        tmp_path,
        {
            "gate": {
                "text": "G",
                "choices": [
                    {"label": "in", "goto": "trap"},
                    {"label": "out", "goto": "end"},
                ],
            },
            "trap": {
                "text": "T",
                "choices": [{"label": "x", "goto": "end", "if": {"all": ["never"]}}],
            },
            "end": {"text": "E"},
        },
    )
    result = tools.check_story(story, depth="full")
    softlock = next(p for p in result["problems"] if p["code"] == "softlock")
    assert softlock["route"] == [0]
    assert tools.play_path(story, softlock["route"])["now"]["not_offered"] == [
        "0: 'x' -- needs flag(s) never"
    ]


def test_the_walk_records_the_shortest_route_to_each_dead_end() -> None:
    story = Story(
        title="T",
        start="a",
        scenes={
            "a": Scene("a", "A", (Choice("long", "b"), Choice("short", "end"))),
            "b": Scene("b", "B", (Choice("on", "end"),)),
            "end": Scene("end", "E"),
        },
        art={},
    )
    assert analyze_story(story).routes == {"end": (1,)}


# --------------------------------------------------------------------------- #
# Playing from a chosen state
# --------------------------------------------------------------------------- #


def yard_story(root: Path, yard: dict[str, Any] | None = None, **extra: Any) -> str:
    """A hub, and a region 'yard' that reads the flag 'warm' on arrival.

    'spar' leads to 'later', which nobody has written yet.
    """
    region = {"exits": ["gate"], "reads": {"flags": ["warm"]}}
    warm_up = {"label": "warm up", "goto": "gate", "effect": {"flags": {"warm": True}}}
    return write_story(
        root,
        {
            "gate": {
                "text": "Hub.",
                "choices": [
                    {"label": "yard", "goto": "yard"},
                    warm_up,
                    {"label": "leave", "goto": "end"},
                ],
            },
            "yard": yard
            or {
                "text": "The yard.",
                "region": region,
                "choices": [
                    {"label": "rest", "goto": "gate", "if": {"all": ["warm"]}},
                    {"label": "spar", "goto": "spar", "if": {"none": ["warm"]}},
                ],
            },
            "spar": {"text": "Spar.", "choices": [{"label": "on", "goto": "later"}]},
            "end": {"text": "End."},
            **extra,
        },
        check="regions",
    )


def test_play_from_a_region_arrival(tmp_path: Path) -> None:
    story = yard_story(tmp_path)
    # The story does not load (spar links to an unwritten scene)...
    assert tools.play_path(story)["ok"] is False
    # ...but a part of it can still be played from its region.
    result = tools.play_path(story, from_region="yard")
    assert result["ok"] is True
    opening = result["opening"]
    assert (opening["region"], opening["arrival"], opening["arrival_states"]) == (
        "yard",
        0,
        2,
    )
    assert opening["when"] == "'warm' is unset"
    assert opening["arrivals"] == ["0: 'warm' is unset", "1: 'warm' is set"]
    assert opening["unwritten_scenes_as_endings"] == 1
    assert result["not_a_witness"] == playtest.NOT_A_WITNESS
    assert result["now"]["offered"] == ["1: 'spar' -> spar [if]"]
    assert "from_region='yard', arrival=0 and choices=[N]" in result["next_steps"][0]
    warm = tools.play_path(story, from_region="yard", arrival=1, choices=[0])
    assert warm["opening"]["state"] == {"flags": ["warm"]}
    assert warm["now"]["scene"] == "gate"
    # An unwritten scene plays as an ending.
    cold = tools.play_path(story, from_region="yard", choices=[1, 0])
    assert (cold["now"]["scene"], cold["now"]["ending"]) == ("later", True)


def test_play_from_a_scene_in_a_chosen_state(tmp_path: Path) -> None:
    story = yard_story(tmp_path)
    result = tools.play_path(
        story, from_scene="yard", state={"flags": ["warm"], "vars": {"gold": 2}}
    )
    assert result["opening"] == {
        "scene": "yard",
        "state": {"flags": ["warm"], "vars": {"gold": 2}},
        "unwritten_scenes_as_endings": 1,
    }
    assert result["now"]["state"] == {"flags": ["warm"], "vars": {"gold": 2}}
    assert "from_scene='yard', the same state and" in result["next_steps"][0]
    bare = tools.play_path(story, from_scene="spar", choices=[0])
    assert bare["opening"]["state"] == {}
    assert bare["now"]["scene"] == "later"


def test_a_region_arrival_shows_the_once_choices_taken(tmp_path: Path) -> None:
    yard = {
        "text": "The yard.",
        "region": {"exits": ["gate"]},
        "choices": [
            {"label": "once", "goto": "yard", "once": True},
            {"label": "back", "goto": "gate"},
        ],
    }
    story = yard_story(tmp_path, yard)
    result = tools.play_path(story, from_region="yard", arrival=1)
    assert result["opening"]["once_taken"] == ["yard#0"]
    assert result["now"]["offered"] == ["1: 'back' -> gate"]


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"from_scene": "yard", "to": "yard"}, "to plays from the story's start"),
        ({"from_scene": "yard", "from_region": "yard"}, "not both"),
        ({"state": {}}, "not both"),
        ({"from_scene": "yard", "arrival": 1}, "it needs from_region"),
        ({"from_region": "yard", "state": {}}, "state goes with from_scene"),
        ({"from_region": "yrd"}, "Did you mean: yard"),
        ({"from_region": "yard", "arrival": 2}, "pass arrival from 0 to 1"),
        ({"from_scene": "yrd"}, "no scene 'yrd'"),
        ({"from_scene": "yard", "state": {"flags": [1]}}, "state 'flags'"),
    ],
)
def test_a_bad_opening_says_what_to_pass(
    tmp_path: Path, args: dict[str, Any], said: str
) -> None:
    result = tools.play_path(yard_story(tmp_path), **args)
    assert result["ok"] is False
    assert said in result["error"]
    assert result["next_steps"]


def test_a_region_that_cannot_be_opened(tmp_path: Path) -> None:
    flags = [f"k{i}" for i in range(17)]
    wide = {
        "text": "Wide.",
        "region": {"exits": ["gate"], "reads": {"flags": flags}},
        "choices": [
            {"label": "any", "goto": "gate", "if": {"any": flags}},
            {"label": "back", "goto": "gate"},
        ],
    }
    lonely = {
        "text": "Alone.",
        "region": {},
        "choices": [{"label": "x", "goto": "end"}],
    }
    fill = {
        "text": "Fill.",
        "choices": [
            {
                "label": "f",
                "goto": "gate",
                "effect": {"flags": dict.fromkeys(flags, True)},
            }
        ],
    }
    story = yard_story(tmp_path, wide, lonely=lonely, fill=fill)
    result = tools.play_path(story, from_region="yard")
    assert "has no list of arrival states" in result["error"]
    assert "from_scene='yard'" in result["next_steps"][0]
    alone = tools.play_path(story, from_region="lonely")
    assert "nothing can arrive at region 'lonely'" in alone["error"]
    # A scene the story does not reach yet can still be read from a state.
    assert tools.play_path(story, from_scene="lonely")["now"]["scene"] == "lonely"


def test_a_region_with_errors_plays_with_a_note(tmp_path: Path) -> None:
    # 'end' leads into the region past its entry: a region-side-entry error.
    yard = {
        "text": "The yard.",
        "region": {"exits": ["gate"]},
        "choices": [{"label": "in", "goto": "inner"}],
    }
    inner = {"text": "In.", "choices": [{"label": "back", "goto": "gate"}]}
    side = {"text": "End.", "choices": [{"label": "in", "goto": "inner"}]}
    story = yard_story(tmp_path, yard, inner=inner, end=side)
    result = tools.play_path(story, from_region="yard")
    assert result["ok"] is True
    assert "may be incomplete" in result["opening"]["note"]


def test_a_story_too_broken_to_open_says_why(tmp_path: Path) -> None:
    story = yard_story(tmp_path, end={"text": "End.", "art": "missing"})
    result = tools.play_path(story, from_scene="yard")
    assert result["ok"] is False
    assert [p["code"] for p in result["problems"]] == ["missing-art"]


def test_a_written_story_plays_from_a_state_with_nothing_stubbed(
    tmp_path: Path,
) -> None:
    result = tools.play_path(
        gate_story(tmp_path), from_scene="gate", state={"items": ["key"]}, choices=[1]
    )
    assert result["opening"] == {"scene": "gate", "state": {"items": ["key"]}}
    assert result["now"]["scene"] == "hall"


@pytest.mark.parametrize(
    ("step", "gate", "shown", "value"),
    [
        (1, {"gte": 2}, "x is 2 or more", 2),
        (1, {"gt": 2.5}, "x is above 2.5", 3),
        (-1, {"lte": 1}, "x is 1 or less", 1),
        (-1, {"lt": 1}, "x is below 1", 0),
    ],
)
def test_a_saturated_arrival_plays_a_number_a_player_can_hold(
    tmp_path: Path, step: int, gate: dict[str, float], shown: str, value: int
) -> None:
    # "lore is 4 or more" starts at a whole number, never at infinity.
    yard = {
        "text": "The yard.",
        "region": {"exits": ["gate"], "reads": {"vars": ["x"]}},
        "choices": [
            {"label": "out", "goto": "gate", "if": {"vars": {"x": gate}}},
            {
                "label": "again",
                "goto": "yard",
                "effect": {"vars": {"x": {"inc": step}}},
            },
        ],
    }
    story = yard_story(tmp_path, yard)
    first = tools.play_path(story, from_region="yard")
    arrivals = first["opening"]["arrivals"]
    [number] = [int(a.split(":")[0]) for a in arrivals if a.endswith(shown)]
    result = tools.play_path(story, from_region="yard", arrival=number)
    assert result["opening"]["state"] == {"vars": {"x": value}}


def test_arrivals_past_the_listed_ones_are_counted(tmp_path: Path) -> None:
    flags = [f"k{i}" for i in range(5)]
    yard = {
        "text": "Many ways in.",
        "region": {"exits": ["gate"], "reads": {"flags": flags}},
        "choices": [
            {"label": "a", "goto": "gate", "if": {"any": flags}},
            {"label": "b", "goto": "gate"},
        ],
    }
    fill = {
        "text": "Fill.",
        "choices": [
            {"label": f, "goto": "gate", "effect": {"flags": {f: True}}} for f in flags
        ],
    }
    story = yard_story(tmp_path, yard, fill=fill)
    opening = tools.play_path(story, from_region="yard", arrival=31)["opening"]
    assert opening["arrival_states"] == 32
    assert len(opening["arrivals"]) == playtest.ARRIVALS_SHOWN
    assert opening["arrivals_not_listed"].startswith("16 more, numbered 16 to 31")
    assert opening["state"] == {"flags": flags}
