"""Declaring a region on its entry scene: format, merge, bundle, members."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import lint_story
from nanorpg.engine.analysis.regions import declared_regions, members, region_scenes
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import merge_stories
from nanorpg.engine.models import (
    Condition,
    ContentError,
    Region,
    Scene,
    Story,
    ValidationError,
)
from nanorpg.engine.validator import validate
from nanorpg_mcp import tools


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _story(raw: dict[str, Any], start: str = "hub", check: str = "regions") -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story("T", start, scenes, {}, check=check)


REGION = {
    "exits": ["hub"],
    "reads": {"flags": ["shut"], "vars": ["bond"]},
    "assume": {"none": ["shut"]},
}


def test_a_region_parses() -> None:
    scene = Scene.from_dict("yard", {"text": "t", "region": REGION})
    assert scene.region == Region(
        exits=("hub",),
        reads_flags=("shut",),
        reads_vars=("bond",),
        assume=Condition(none_flags=("shut",)),
    )
    assert Scene.from_dict("yard", {"text": "t", "region": {}}).region == Region()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "scene 'yard' 'region' must be an object"),
        ({"exit": []}, "unknown field"),
        ({"exits": ["hub", "hub"]}, "'exits' lists 'hub' more than once"),
        ({"exits": ["yard"]}, "lists its own entry 'yard' as an exit"),
        ({"reads": {"flag": []}}, "unknown field"),
        ({"reads": {"vars": ["a", "a"]}}, "reads 'vars' lists 'a' more than once"),
        ({"reads": {"items": "a"}}, "must be a list of strings"),
        ({"assume": {"nope": 1}}, "unknown field"),
    ],
)
def test_a_bad_region_is_refused(raw: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message) as caught:
        Scene.from_dict("yard", {"text": "t", "region": raw})
    assert caught.value.problems[0].scene == "yard"


def test_a_region_exit_must_exist() -> None:
    story = _story({"hub": {"text": "t", "region": {"exits": ["gone"]}}})
    with pytest.raises(ValidationError) as caught:
        validate(story)
    [problem] = caught.value.problems
    assert problem.code == "region-missing-exit"
    assert problem.message == "scene 'hub' region exit 'gone' does not exist"


def test_a_region_round_trips_through_a_bundle() -> None:
    story = _story(
        {
            "hub": {"text": "t", "choices": [_go("yard")]},
            "yard": {"text": "y", "region": REGION, "choices": [_go("hub")]},
            "bare": {"text": "b", "region": {}},
        }
    )
    bundle = bundle_story(story)
    assert bundle["scenes"]["yard"]["region"] == REGION
    assert bundle["scenes"]["bare"]["region"] == {}
    assert parse_bundle(json.loads(json.dumps(bundle))) == story


# --------------------------------------------------------------------------- #
# Expansions
# --------------------------------------------------------------------------- #


def _base() -> Story:
    return _story(
        {
            "hub": {"text": "t", "choices": [_go("yard")]},
            "yard": {"text": "y", "region": REGION, "choices": [_go("hub")]},
        }
    )


def test_a_pack_widens_a_base_region() -> None:
    pack = _story(
        {
            "yard": {
                "text": "",
                "region": {"exits": ["camp", "hub"], "reads": {"flags": ["token"]}},
            }
        }
    )
    region = merge_stories(_base(), pack).scenes["yard"].region
    assert region == Region(
        exits=("hub", "camp"),
        reads_flags=("shut", "token"),
        reads_vars=("bond",),
        assume=Condition(none_flags=("shut",)),
    )


def test_a_pack_cannot_narrow_where_a_base_region_starts() -> None:
    pack = _story({"yard": {"text": "", "region": {"assume": {"all": ["x"]}}}})
    with pytest.raises(ContentError, match="adds an 'assume' to region 'yard'"):
        merge_stories(_base(), pack)


def test_a_pack_may_declare_a_region_on_a_base_scene_or_its_own() -> None:
    pack = _story(
        {
            "hub": {"text": "", "region": {"exits": ["yard"]}},
            "camp": {"text": "c", "region": {}},
        }
    )
    merged = merge_stories(_base(), pack)
    assert merged.scenes["hub"].region == Region(exits=("yard",))
    assert merged.scenes["camp"].region == Region()
    # A pack that declares none leaves the base's alone.
    plain = merge_stories(_base(), _story({"yard": {"text": ""}}))
    assert plain.scenes["yard"].region == _base().scenes["yard"].region


# --------------------------------------------------------------------------- #
# Members
# --------------------------------------------------------------------------- #


def test_members_stop_at_the_exits() -> None:
    story = _story(
        {
            "hub": {"text": "t", "choices": [_go("yard")]},
            "yard": {
                "text": "y",
                "region": {"exits": ["hub"]},
                "choices": [_go("ring"), _go("hub")],
            },
            "ring": {"text": "r", "choices": [_go("yard"), _go("ring"), _go("hub")]},
        }
    )
    assert members(story, "yard") == {"yard", "ring"}
    assert declared_regions(story) == {"yard": Region(exits=("hub",))}


def test_a_region_with_no_exits_runs_to_its_endings_which_stay_outside() -> None:
    story = _story(
        {
            "hub": {"text": "t", "region": {}, "choices": [_go("a"), _go("b")]},
            "a": {"text": "a", "choices": [_go("end")]},
            "b": {"text": "b", "choices": [_go("hub")]},
            "end": {"text": "e"},
        }
    )
    # An ending is never a member: the region ends there, as at an exit.
    assert members(story, "hub") == {"hub", "a", "b"}


def test_regions_may_nest() -> None:
    story = _story(
        {
            "hub": {"text": "t", "choices": [_go("outer")]},
            "outer": {
                "text": "o",
                "region": {"exits": ["hub"]},
                "choices": [_go("inner"), _go("hub")],
            },
            "inner": {
                "text": "i",
                "region": {"exits": ["outer"]},
                "choices": [_go("deep"), _go("outer")],
            },
            "deep": {"text": "d", "choices": [_go("inner")]},
        }
    )
    assert members(story, "outer") == {"outer", "inner", "deep"}
    assert members(story, "inner") == {"inner", "deep"}
    assert region_scenes(story) == {"outer", "inner", "deep"}


def test_a_dangling_goto_leads_nowhere() -> None:
    story = _story({"hub": {"text": "t", "region": {}, "choices": [_go("unwritten")]}})
    assert members(story, "hub") == {"hub"}


def test_a_scene_in_a_region_is_left_to_its_region() -> None:
    gap = {"text": "g", "choices": [_go("hub", **{"if": {"all": ["f"]}})]}
    loose = _story({"hub": {"text": "t", "choices": [_go("g")]}, "g": gap})
    assert "not-total" in [f.code for f in lint_story(loose)]
    held = _story(
        {"hub": {"text": "t", "choices": [_go("g")]}, "g": {**gap, "region": {}}}
    )
    assert "not-total" not in [f.code for f in lint_story(held)]


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #


def _write(root: Path, scenes: dict[str, Any]) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    meta = {"title": "T", "start": "hub", "check": "regions"}
    (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return str(root)


def test_write_scene_declares_a_region(tmp_path: Path) -> None:
    path = _write(tmp_path, {"hub": {"text": "t", "choices": [_go("yard")]}})
    result = tools.write_scene(
        path,
        "yard",
        "The yard.",
        choices=[{"label": "back", "goto": "hub"}],
        region={"exits": ["hub"], "reads": {"flags": ["shut"]}},
    )
    assert result["ok"] is True
    read = tools.read_scene(path, "yard")
    assert read["scene"]["region"] == {"exits": ["hub"], "reads": {"flags": ["shut"]}}


def test_write_scene_refuses_a_bad_region(tmp_path: Path) -> None:
    path = _write(tmp_path, {"hub": {"text": "t"}})
    result = tools.write_scene(path, "yard", "y", region={"exits": ["yard"]})
    assert result["ok"] is False
    assert "lists its own entry 'yard' as an exit" in result["problems"][0]["message"]


def test_a_missing_exit_gets_a_fix(tmp_path: Path) -> None:
    path = _write(tmp_path, {"hub": {"text": "t", "region": {"exits": ["gone"]}}})
    [problem] = [
        p
        for p in tools.check_story(path)["problems"]
        if p["code"] == "region-missing-exit"
    ]
    assert "fix the id in its 'exits'" in problem["fix"]
