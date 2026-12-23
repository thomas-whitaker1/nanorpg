"""Narrowing the reading and checking tools to one author's slice."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanorpg_mcp import tools
from nanorpg_mcp.scope import file_key


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


#: Two slices share the e3_ prefix and are told apart by file.
FILES: dict[str, dict[str, Any]] = {
    "hub.json": {
        "hub": {
            "text": "The hall.",
            "choices": [_go("e3_camp"), _go("e3_abbey"), _go("e2_road")],
        },
        "end": {"text": "The end."},
    },
    "e2_road.json": {
        "e2_road": {
            "text": "A road.",
            "choices": [_go("hub", effect={"flags": {"e2_seen": True}})],
        },
    },
    "e3_camp.json": {
        "e3_camp": {
            "text": "A camp.",
            "choices": [
                _go("e3_camp_fire", effect={"vars": {"arms": {"inc": 1}}}),
            ],
        },
        "e3_camp_fire": {
            "text": "A fire.",
            "choices": [_go("end", **{"if": {"all": ["e2_seen"]}}), _go("hub")],
        },
    },
    "e3_abbey.json": {
        "e3_abbey": {
            "text": "An abbey.",
            "choices": [_go("end", **{"if": {"vars": {"arms": {"gte": 1}}}})],
        },
        "e3_abbey_cell": {"text": "A cell, unreachable."},
    },
}


def _story(root: Path) -> str:
    (root / "scenes").mkdir(parents=True)
    for name, scenes in FILES.items():
        (root / "scenes" / name).write_text(json.dumps(scenes), "utf-8")
    meta = {"title": "T", "start": "hub"}
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    return str(root)


def _ids(result: dict[str, Any]) -> list[str]:
    return [scene["id"] for scene in result["scenes"]]


def test_a_file_is_named_however_the_answers_showed_it() -> None:
    assert file_key("e3_camp") == "scenes/e3_camp.json"
    assert file_key("e3_camp.json") == "scenes/e3_camp.json"
    assert file_key("scenes\\e3_camp.json") == "scenes/e3_camp.json"


def test_an_overview_narrows_by_prefix_and_by_file(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    whole = tools.story_overview(root)
    assert "scope" not in whole and "problems_elsewhere" not in whole
    by_prefix = tools.story_overview(root, prefix="e3_")
    assert sorted(_ids(by_prefix)) == [
        "e3_abbey",
        "e3_abbey_cell",
        "e3_camp",
        "e3_camp_fire",
    ]
    assert by_prefix["scope"] == {"prefix": "e3_", "scenes": 4}
    by_file = tools.story_overview(root, prefix="e3_", files=["e3_camp"], show="all")
    assert _ids(by_file) == ["e3_camp", "e3_camp_fire"]
    assert by_file["scope"]["files"] == ["scenes/e3_camp.json"]
    flags = [key["name"] for key in by_file["state"]["flags"]]
    assert flags == ["e2_seen"]  # read in the camp, set elsewhere
    assert [key["name"] for key in by_file["state"]["vars"]] == ["arms"]
    abbey = tools.story_overview(root, files=["e3_abbey.json"])
    assert [p["scene"] for p in abbey["problems"]] == ["e3_abbey_cell"]
    assert abbey["problems_elsewhere"] == 0


def test_a_filter_that_matches_nothing_lists_what_there_is(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    result = tools.story_overview(root, prefix="e9_")
    assert result["scenes"] == []
    assert "Scene id prefixes: e2_, e3_;" in result["next_steps"][0]
    assert "scenes/e3_abbey.json" in result["next_steps"][0]


def test_a_check_narrows_its_problems_and_endings(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    whole = tools.check_story(root, depth="full")
    assert "scope" not in whole
    camp = tools.check_story(root, depth="full", files=["e3_camp"])
    assert camp["scope"] == {"files": ["scenes/e3_camp.json"], "scenes": 2}
    assert camp["problems"] == []
    assert camp["verdict"] == "clean"
    # Said beside it: the part is clean, the story is not.
    assert list(camp)[:2] == ["verdict", "verdict_elsewhere"]
    assert camp["verdict_elsewhere"] == whole["verdict"] == "warnings"
    assert "verdict_elsewhere" not in whole
    assert camp["warnings_elsewhere"] == len(whole["problems"])
    assert camp["errors_elsewhere"] == 0
    assert camp["endings"] == [] and camp["routes"] == {}
    # No route to read, so the next step does not send the author to one.
    assert "play_path with to=" in camp["next_steps"][-1]
    abbey = tools.check_story(root, prefix="e3_abbey")
    assert [p["scene"] for p in abbey["problems"]] == ["e3_abbey_cell"]
    hub = tools.check_story(root, depth="full", prefix="en")
    assert hub["endings"] == ["end"] and list(hub["routes"]) == ["end"]


def test_a_part_lists_its_local_keys_with_setters_and_readers(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    meta = {
        "title": "T",
        "start": "hub",
        "initial": {"vars": {"arms": 0}},
        "terms": {"rank": {"cases": [{"if": {"all": ["e2_seen"]}}], "else": "x"}},
    }
    meta["terms"]["rank"]["cases"][0]["text"] = "Sir"
    (Path(root) / "meta.json").write_text(json.dumps(meta), "utf-8")
    result = tools.story_overview(root, files=["e3_camp"], show="keys")
    assert "scenes" not in result
    [seen] = result["state"]["flags"]
    assert seen == {
        "name": "e2_seen",
        "set_by": [],
        "set_elsewhere": {"e2_road": 1},
        "read_by": ["e3_camp_fire#0"],
        "read_elsewhere": {"terms": 1},
        "local": False,
    }
    [arms] = result["state"]["vars"]
    assert arms["set_by"] == ["e3_camp#0"]
    assert arms["set_elsewhere"] == {"start": 1}
    # Picked by file, what is elsewhere is counted by file: the abbey shares
    # the camp's prefix but not its file.
    assert arms["read_elsewhere"] == {"e3_abbey": 1}
    road = tools.story_overview(root, files=["e2_road"], show="keys")
    assert road["state"]["flags"][0]["read_elsewhere"] == {"e3_camp": 1, "terms": 1}
    by_prefix = tools.story_overview(root, prefix="e2_", show="keys")
    assert by_prefix["state"]["flags"][0]["read_elsewhere"] == {"e3_": 1, "terms": 1}
    assert "terms" not in by_prefix and "art" not in by_prefix


def test_a_key_only_its_part_touches_is_local(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    scenes = json.loads((Path(root) / "scenes" / "e3_camp.json").read_text())
    scenes["e3_camp"]["choices"][0]["effect"]["flags"] = {"fed": True}
    scenes["e3_camp_fire"]["choices"][1]["if"] = {"all": ["fed"]}
    scenes["e3_camp"]["region"] = {"exits": ["hub", "end"], "assume": {"none": ["fed"]}}
    (Path(root) / "scenes" / "e3_camp.json").write_text(json.dumps(scenes), "utf-8")
    result = tools.story_overview(root, files=["e3_camp"], show="keys")
    [fed] = [k for k in result["state"]["flags"] if k["name"] == "fed"]
    assert fed["local"] is True
    assert fed["read_by"] == ["e3_camp region assume", "e3_camp_fire#1"]
    assert "read_elsewhere" not in fed and "set_elsewhere" not in fed
    scenes_only = tools.story_overview(root, show="scenes")
    assert "state" not in scenes_only and scenes_only["scenes"]


def test_a_story_wide_note_belongs_to_the_part_whose_key_it_names(
    tmp_path: Path,
) -> None:
    root = _story(tmp_path / "s")
    scenes = json.loads((Path(root) / "scenes" / "e3_camp.json").read_text())
    scenes["e3_camp"]["choices"][0]["effect"]["flags"] = {"camp_lit": True}
    (Path(root) / "scenes" / "e3_camp.json").write_text(json.dumps(scenes), "utf-8")
    camp = tools.check_story(root, files=["e3_camp"])
    assert [p["code"] for p in camp["problems"]] == ["write-only-flag"]
    assert "'camp_lit'" in camp["problems"][0]["message"]
    road = tools.check_story(root, files=["e2_road"])
    assert "write-only-flag" not in [p["code"] for p in road["problems"]]
    assert road["warnings_elsewhere"] >= 1
    # A story-wide error is everybody's.
    meta = json.loads((Path(root) / "meta.json").read_text())
    meta["addons"] = ["no_such_addon"]
    (Path(root) / "meta.json").write_text(json.dumps(meta), "utf-8")
    broken = tools.check_story(root, files=["e2_road"])
    assert broken["verdict"] == "errors"


def test_one_key_in_full(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    result = tools.story_overview(root, key="arms")
    assert result["state"]["vars"] == [
        {"name": "arms", "set_by": ["e3_camp#0"], "read_by": ["e3_abbey#0"]}
    ]
    assert result["state"]["flags"] == []
    typo = tools.story_overview(root, key="armz")
    assert typo["ok"] is False
    assert "Did you mean: arms" in typo["error"]
    assert "Did you mean" not in tools.story_overview(root, key="qqq")["error"]


def test_a_new_scene_joins_the_file_of_the_scene_it_extends(tmp_path: Path) -> None:
    root = _story(tmp_path / "s")
    written = tools.write_scene(root, "e3_camp_fire_out", "Ashes.")
    assert written["file"] == "scenes/e3_camp.json"
    other = tools.write_scene(root, "e3_campaign", "A campaign.")
    assert other["file"] != "scenes/e3_camp.json"
