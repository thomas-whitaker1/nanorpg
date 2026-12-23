"""Answers a small model can act on: readable routes, counts explained,
witnessed arrivals, coded argument errors and a smaller default overview."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from nanorpg.engine.analysis.regions import region_statics
from nanorpg.engine.loader import load_story
from nanorpg.engine.witness import WITNESS_FILE
from nanorpg_mcp import playtest, tools

FIXTURE = Path(__file__).parent / "fixtures" / "stories" / "regions"
WITNESSES = FIXTURE / "witnesses.json"


def _fair(root: Path, *, witnessed: bool = True) -> str:
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("witnesses.json"))
    if witnessed:
        shutil.copy(WITNESSES, root / WITNESS_FILE)
    return str(root)


def _chain(root: Path, length: int) -> str:
    """Scenes s0 -> s1 -> ... -> end, one choice each: a long, plain route."""
    scenes: dict[str, Any] = {
        f"s{i}": {
            "text": f"Step {i}.",
            "choices": [{"label": "On", "goto": f"s{i + 1}"}],
        }
        for i in range(length)
    }
    scenes[f"s{length}"] = {"text": "The end."}
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    (root / "meta.json").write_text(json.dumps({"title": "T", "start": "s0"}), "utf-8")
    return str(root)


# --------------------------------------------------------------------------- #
# Routes: where they came from, and their last steps by name
# --------------------------------------------------------------------------- #


def test_play_to_a_scene_says_how_it_got_there(tmp_path: Path) -> None:
    root = _chain(tmp_path / "s", 20)
    result = tools.play_path(root, to="s15")
    assert result["route_to"] == [0] * 15
    assert result["route_to_from"] == "search"
    assert result["route_to_through"] == [
        "... 3 earlier step(s)",
        *(f"s{i}#0" for i in range(3, 15)),
    ]
    # No choices after it: steps is empty, and the answer says why.
    assert result["steps"] == []
    assert "no choices followed to='s15'" in result["note"]
    onward = tools.play_path(root, to="s15", choices=[0])
    assert "note" not in onward and len(onward["steps"]) == 1


def test_a_short_route_is_traced_whole() -> None:
    story = load_story(FIXTURE)
    assert playtest.brief_trace(story, [3, 0]) == ["gate#3", "road#0"]


def test_a_route_from_a_witness_is_named_after_it(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.play_path(root, to="home_squire")
    assert result["route_to_from"] == "witness 'home_squire'"
    assert result["route_to_through"][-1] == "road#1"


def test_a_region_check_traces_the_way_in_and_its_witnessed_arrivals(
    tmp_path: Path,
) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.check_story(root, region="lists")
    assert result["route_to_entry_from"] == "witness 'home_knight'"
    assert result["route_to_entry_through"] == ["gate#0"]
    arrivals = result["arrivals_witnessed"]
    assert arrivals["arrival_states"] == result["region"]["arrival_states"]
    assert arrivals["witnessed"] == len(arrivals["by_arrival"]) > 0
    # The knight's route enters the lists twice, in two arrival states.
    assert arrivals["by_arrival"] == {"6": ["home_knight"], "10": ["home_knight"]}
    assert set(arrivals["not_witnessed"]).isdisjoint(map(int, arrivals["by_arrival"]))
    # Endings count with the region's reachability, not with its members.
    assert "not a member" in result["region"]["legend"]


def test_a_region_arrival_names_a_witness_that_enters_in_it(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    played = tools.play_path(root, from_region="lists", arrival=6)
    witness = played["opening"]["witness"]
    assert witness["label"] == "home_knight"
    assert witness["route_to_entry"] == [0]
    assert "save_witness" in witness["note"]
    bare = _fair(tmp_path / "bare", witnessed=False)
    alone = tools.play_path(bare, from_region="lists", arrival=6)["opening"]["witness"]
    assert alone.startswith("no saved witness enters the region")


# --------------------------------------------------------------------------- #
# Argument errors carry a coded problem, like everything else
# --------------------------------------------------------------------------- #


def test_argument_errors_are_problems_with_a_code_and_a_fix(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    cases = {
        "unknown-scene": tools.read_scene(root, "gatee"),
        "unknown-region": tools.check_story(root, region="list"),
        "not-a-story": tools.story_overview(str(tmp_path / "nowhere")),
        "bad-argument": tools.set_story_info(root),
    }
    for code, answer in cases.items():
        assert answer["ok"] is False
        [record] = answer["problems"]
        assert record["code"] == code
        assert record["message"] == answer["error"]
        assert record["fix"] and record["severity"] == "error"


# --------------------------------------------------------------------------- #
# A part's overview lists its scenes; the keys are a call away
# --------------------------------------------------------------------------- #


def test_a_part_of_a_story_shows_its_scenes_by_default(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    part = tools.story_overview(root, prefix="h")
    assert "scenes" in part and "state" not in part and "title" not in part
    assert any("show='keys'" in step for step in part["next_steps"])
    whole = tools.story_overview(root)
    assert {"scenes", "state", "title"} <= set(whole)
    keys = tools.story_overview(root, prefix="h", show="keys")
    assert "state" in keys and "scenes" not in keys
    nothing = tools.story_overview(root, prefix="zz")
    assert not any("show='keys'" in step for step in nothing["next_steps"])


def _write(root: Path, scenes: dict[str, Any], start: str) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    meta = {"title": "T", "start": start, "check": "regions"}
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    return str(root)


def test_an_arrival_the_region_rules_out_is_not_counted(tmp_path: Path) -> None:
    root = _write(
        tmp_path / "s",
        {
            "gate": {
                "text": "g",
                "choices": [
                    {"label": "in", "goto": "yard"},
                    {
                        "label": "warm",
                        "goto": "gate",
                        "effect": {"flags": {"warm": True}},
                    },
                    {"label": "end", "goto": "end"},
                ],
            },
            "yard": {
                "text": "y",
                "region": {
                    "exits": ["gate"],
                    "reads": {"flags": ["warm"]},
                    "assume": {"none": ["warm"]},
                },
                "choices": [{"label": "out", "goto": "gate", "if": {"none": ["warm"]}}],
            },
            "end": {"text": "e"},
        },
        "gate",
    )
    story = load_story(Path(root))
    [statics] = region_statics(story, ["yard"])
    # Warm, then in: an arrival the assume rules out (the check says so).
    found = playtest.witnessed_arrivals(
        story, statics, [("cold", [0]), ("warm", [1, 0])]
    )
    assert found == {0: [("cold", [0])]}


def test_a_region_at_the_start_lists_no_witnessed_arrivals(tmp_path: Path) -> None:
    root = _write(
        tmp_path / "s",
        {
            "a": {
                "text": "a",
                "region": {"exits": ["b"]},
                "choices": [{"label": "on", "goto": "b"}],
            },
            "b": {"text": "b", "choices": [{"label": "on", "goto": "end"}]},
            "end": {"text": "e"},
        },
        "a",
    )
    result = tools.check_story(root, region="a")
    assert result["ok"] is True and "arrivals_witnessed" not in result
