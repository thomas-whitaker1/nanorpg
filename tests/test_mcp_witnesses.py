"""Witness routes from the server: save one, repair the broken, play to a scene."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import repair
from nanorpg_mcp import stories, tools, witnesses
from nanorpg_mcp.witnesses import WITNESS_FILE, repair_route

FIXTURE = Path(__file__).parent / "fixtures" / "stories" / "regions"
WITNESSES = FIXTURE / "witnesses.json"
KNIGHT = [0, 0, 0, 1, 0, 1, 0, 0, 2, 2, 2, 3, 0]


def _fair(root: Path, *, witnessed: bool = True) -> Path:
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("witnesses.json"))
    if witnessed:
        shutil.copy(WITNESSES, root / WITNESS_FILE)
    return root


def _scenes(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((root / "scenes" / "fair.json").read_text())
    return data


def _save(root: Path, scenes: dict[str, Any]) -> None:
    (root / "scenes" / "fair.json").write_text(json.dumps(scenes), "utf-8")


def _cheer(root: Path) -> None:
    """Fill in the lists: a win is now cheered before the herald calls you."""
    scenes = _scenes(root)
    scenes["joust"]["choices"][0]["goto"] = "cheer"
    scenes["cheer"] = {
        "text": "The crowd cheers.",
        "choices": [{"label": "Ride on", "goto": "herald"}],
    }
    _save(root, scenes)


def _routes(root: Path) -> dict[str, list[int]]:
    return {
        label: list(route)
        for label, route in witnesses.routes_in([root / WITNESS_FILE])
    }


# --------------------------------------------------------------------------- #
# save_witness
# --------------------------------------------------------------------------- #


def test_save_witness_replays_then_stores_one_route_per_line(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    result = tools.save_witness(str(root), "home_squire", [2, 2, 2, 3, 1])
    assert result["ok"] is True
    assert (result["action"], result["reaches"], result["ending"]) == (
        "added",
        "home_squire",
        True,
    )
    again = tools.save_witness(str(root), "home_squire", [2, 2, 2, 3, 1])
    assert again["action"] == "replaced"
    tools.save_witness(str(root), "road", [2, 2, 2, 3])
    text = (root / WITNESS_FILE).read_text("utf-8")
    assert text.splitlines()[1] == '  "home_squire": [2,2,2,3,1],'
    assert _routes(root) == {"home_squire": [2, 2, 2, 3, 1], "road": [2, 2, 2, 3]}
    assert tools.check_story(str(root), depth="full")["witnesses"] == [
        str(root / WITNESS_FILE)
    ]


def test_save_witness_refuses_a_route_the_game_refuses(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    result = tools.save_witness(str(root), "bad", [2, 9])
    assert result["ok"] is False
    assert "refused at step 1: 'gate' choice 9" in result["error"]
    assert "choices=[2]" in result["next_steps"][0]
    assert "route_to in front of them" in result["next_steps"][1]
    assert not (root / WITNESS_FILE).exists()


@pytest.mark.parametrize("file", ["../w.json", "w.txt", "a\\b.json"])
def test_a_witness_file_is_a_plain_json_name(tmp_path: Path, file: str) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.save_witness(str(root), "x", [2], file=file)
    assert result["ok"] is False
    assert "plain .json file name" in result["error"]


def test_the_witness_tools_need_a_story_directory(tmp_path: Path) -> None:
    result = tools.repair_witnesses(str(tmp_path))
    assert result["ok"] is False
    assert "not a story directory" in result["error"]


# --------------------------------------------------------------------------- #
# repair_witnesses
# --------------------------------------------------------------------------- #


def test_a_filled_region_breaks_its_routes_and_repair_reroutes_them(
    tmp_path: Path,
) -> None:
    root = _fair(tmp_path / "fair")
    _cheer(root)
    broken = tools.check_story(str(root), region="lists")
    refused = [p for p in broken["problems"] if p["code"] == "witness-broken"]
    # The broken route is named by label; its steps would only be noise.
    assert refused and "route" not in refused[0]
    assert broken["verdict"] == "warnings" and next(iter(broken)) == "verdict"
    assert "repair_witnesses" in refused[0]["fix"]
    assert any("repair_witnesses" in s for s in broken["next_steps"])
    looked = tools.repair_witnesses(str(root), dry_run=True)
    assert looked["repaired"] == {"home_knight": {"was": 13, "now": 15}}
    assert looked["saved"] is False
    assert _routes(root)["home_knight"] == KNIGHT
    result = tools.repair_witnesses(str(root))
    assert result["saved"] is True
    assert result["repaired"] == {"home_knight": {"was": 13, "now": 15}}
    assert result["already_fine"] == 1 and result["still_broken"] == {}
    assert _routes(root)["home_knight"] == [0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 2, 2, 2, 3, 0]
    clean = tools.check_story(str(root), depth="full")
    assert clean["verdict"] == "clean", clean["problems"]
    nothing = tools.repair_witnesses(str(root))
    assert nothing["repaired"] == {} and nothing["already_fine"] == 2


def test_a_route_that_cannot_be_repaired_is_listed(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    tools.save_witness(str(root), "home_squire", [2, 2, 2, 3, 1])
    tools.save_witness(str(root), "lost", [2, 2, 2, 3])
    tools.save_witness(str(root), "home_knight", [2, 2, 2, 3, 1])
    scenes = _scenes(root)
    scenes["road"]["choices"][1]["if"] = {"all": ["t_knight"]}
    _save(root, scenes)
    result = tools.repair_witnesses(str(root))
    assert result["still_broken"]["home_squire"].startswith(
        "refused at step 4: 'road' choice 1"
    )
    assert result["still_broken"]["home_knight"].startswith("refused at step 4")
    assert "lost" not in result["still_broken"]  # it never named its end
    assert "save_witness" in result["next_steps"][0]
    scenes["road"]["choices"][1]["if"] = {"all": ["t_squire"]}
    _save(root, scenes)
    astray = tools.repair_witnesses(str(root))
    assert astray["still_broken"] == {
        "home_knight": "it now ends at 'home_squire', not at 'home_knight'; no "
        "way through the regions before it puts the rest of the route back on "
        "track"
    }


def test_repair_needs_a_witness_file(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    result = tools.repair_witnesses(str(root))
    assert result["ok"] is False
    assert "save_witness" in result["next_steps"][0]


def test_a_route_that_needs_more_splices_than_allowed_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fair(tmp_path / "fair")
    _cheer(root)
    story = stories.load(root)
    assert repair_route(story, KNIGHT, "home_knight") is not None
    # The knight crosses the lists twice: one splice is not enough.
    monkeypatch.setattr(repair, "REPAIR_SPLICES", 1)
    assert repair_route(story, KNIGHT, "home_knight") is None


def test_a_route_through_a_region_that_loops_is_still_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fair(tmp_path / "fair")
    scenes = _scenes(root)
    # The joust may now be ridden again and again before it ends.
    scenes["joust"]["choices"].insert(0, {"label": "Again", "goto": "joust"})
    _save(root, scenes)
    story = stories.load(root)
    # A search that may expand only the entry finds no way out of it.
    monkeypatch.setattr(repair, "REPAIR_NODES", 1)
    assert repair_route(story, [0, 7], "label") is None
    monkeypatch.setattr(repair, "REPAIR_NODES", 2000)
    # A label that is no scene: any route that replays to the end will do.
    assert repair_route(story, [0, 1, 0, 1, 0, 1], "cover_1") is not None


# --------------------------------------------------------------------------- #
# play_path to a scene
# --------------------------------------------------------------------------- #


def test_play_path_plays_to_a_scene_then_on(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.play_path(str(root), [1], to="herald")
    assert result["route_to"] == [0, 0, 0]
    assert result["now"]["scene"] == "gate"
    # The way there is route_to: the steps start at the herald.
    assert [step["scene"] for step in result["steps"]] == ["herald"]
    assert "earlier_steps" not in result
    assert "to='herald' and choices=[1, N]" in result["next_steps"][0]
    searched = tools.play_path(
        str(_fair(tmp_path / "bare", witnessed=False)), to="road"
    )
    assert searched["now"]["scene"] == "road"
    assert searched["route_to"]


def test_play_path_says_why_it_found_no_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    unknown = tools.play_path(str(root), to="harald")
    assert "Did you mean: herald" in unknown["error"]
    scenes = _scenes(root)
    scenes["gate"]["choices"][0]["if"] = {"all": ["never_set"]}
    _save(root, scenes)
    dead = tools.play_path(str(root), to="herald")
    assert dead["ok"] is False
    assert "it can never be reached" in dead["error"]
    monkeypatch.setattr("nanorpg_mcp.playtest.DEFAULT_MAX_STATES", 1)
    unsure = tools.play_path(
        str(_fair(tmp_path / "f2", witnessed=False)), to="home_knight"
    )
    assert "none was found" in unsure["error"]
    # Unlinked altogether: said, not a traceback.
    scenes = _scenes(root)
    scenes["road"]["choices"][0]["goto"] = "home_squire"
    _save(root, scenes)
    unlinked = tools.play_path(str(root), to="home_knight")
    assert unlinked["ok"] is False
    assert "no choice of any scene the start leads to links to it" in unlinked["error"]


def test_a_repair_keeps_a_good_route_and_never_changes_its_end(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    story = stories.load(root)
    assert repair_route(story, KNIGHT, "home_knight") == KNIGHT
    _cheer(root)
    story = stories.load(root)
    # Re-routed, the knight's route ends at the knight's home -- never at a
    # squire's, whatever its label claims.
    assert repair_route(story, KNIGHT, "home_squire") is None


# --------------------------------------------------------------------------- #
# generate_witnesses
# --------------------------------------------------------------------------- #


def test_generate_finds_routes_and_keeps_the_ones_there(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    tools.save_witness(str(root), "mine", [2, 2, 2, 3])
    looked = tools.generate_witnesses(str(root), dry_run=True)
    assert looked["saved"] is False and looked["added"]
    assert looked["routes"] == 1 + looked["added"]
    assert set(looked["endings_reached"]) <= {"home_knight", "home_squire"}
    assert list(_routes(root)) == ["mine"]
    result = tools.generate_witnesses(str(root))
    assert result["saved"] is True and result["added"] == looked["added"]
    assert result["unconfirmed"] == {"scenes": 0, "choices": 0, "first": []}
    assert next(iter(_routes(root))) == "mine"
    assert tools.check_story(str(root), depth="full")["verdict"] == "clean"
    again = tools.generate_witnesses(str(root))
    assert again["added"] == 0 and again["saved"] is False


def test_generate_names_what_it_cannot_reach(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    scenes = _scenes(root)
    scenes["road"]["choices"].append(
        {"label": "Fly", "goto": "herald", "if": {"all": ["wings"]}}
    )
    _save(root, scenes)
    result = tools.generate_witnesses(str(root))
    assert result["unconfirmed"]["choices"] == 1
    assert result["unconfirmed"]["first"] == ["'road' choice 3"]
    assert "play_path" in result["next_steps"][0]
    assert "search_stopped" not in result
    stopped = tools.generate_witnesses(str(root), max_plays=1000)
    assert stopped["search_stopped"] == "max_plays was spent"
    assert "larger max_plays" in stopped["next_steps"][0]


def test_a_witness_gone_astray_is_warned_of_and_repaired(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    _cheer(root)
    scenes = _scenes(root)
    # The squire's road now ends at the knight's homecoming: the route still
    # replays, to the wrong ending.
    scenes["road"]["choices"][1]["goto"] = "home_knight"
    _save(root, scenes)
    checked = tools.check_story(str(root), depth="full")
    astray = [p for p in checked["problems"] if p["code"] == "witness-astray"]
    assert astray and "repair_witnesses" in astray[0]["fix"]
    fixed = tools.repair_witnesses(str(root))
    assert "home_squire" in fixed["still_broken"]
    assert "now ends at 'home_knight'" in fixed["still_broken"]["home_squire"]


def test_generate_fresh_starts_from_nothing(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=False)
    tools.save_witness(str(root), "mine", [2, 2, 2, 3])
    looked = tools.generate_witnesses(str(root), fresh=True, dry_run=True)
    assert looked["replaced"] == 1 and looked["saved"] is False
    assert list(_routes(root)) == ["mine"]
    result = tools.generate_witnesses(str(root), fresh=True)
    assert result["saved"] is True and result["replaced"] == 1
    assert result["dropped"] == ["mine"] and "dropped_not_shown" not in result
    assert "mine" not in _routes(root)
    assert len(_routes(root)) == result["added"] == result["routes"]
    assert tools.check_story(str(root), depth="full")["verdict"] == "clean"
    # No file yet: nothing to replace.
    bare = _fair(tmp_path / "bare", witnessed=False)
    assert tools.generate_witnesses(str(bare), fresh=True)["replaced"] == 0
    # Many dropped: the first are named, the rest counted.
    many = {f"hand_{n:02d}": [2] for n in range(witnesses.SHOWN_MISSING + 1)}
    (bare / WITNESS_FILE).write_text(
        json.dumps({"nanorpg_witnesses": 1, "routes": many}), "utf-8"
    )
    crowded = tools.generate_witnesses(str(bare), fresh=True, dry_run=True)
    assert len(crowded["dropped"]) == witnesses.SHOWN_MISSING
    assert crowded["dropped_not_shown"] == 1
