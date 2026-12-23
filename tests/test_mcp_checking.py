"""check_story on a 'regions' story: modes, one region, witnesses, contracts."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from nanorpg_mcp import tools
from nanorpg_mcp.witnesses import WITNESS_DIR, WITNESS_FILE

FIXTURE = Path(__file__).parent / "fixtures" / "stories" / "regions"
WITNESSES = FIXTURE / "witnesses.json"


def _fair(root: Path, *, witnessed: bool = False) -> Path:
    """A copy of the regions fixture story; with its witnesses beside it."""
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("witnesses.json"))
    if witnessed:
        shutil.copy(WITNESSES, root / WITNESS_FILE)
    return root


def _scenes(root: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((root / "scenes" / "fair.json").read_text())
    return data


def _save(root: Path, scenes: dict[str, Any]) -> None:
    (root / "scenes" / "fair.json").write_text(json.dumps(scenes), "utf-8")


def codes(result: dict[str, Any]) -> list[str]:
    return [p["code"] for p in result["problems"]]


def test_a_full_regions_check_reports_its_mode_regions_and_reach(
    tmp_path: Path,
) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    result = tools.check_story(str(root), depth="full")
    assert result["mode"] == "regions"
    assert result["verdict"] == "clean", result["problems"]
    assert result["regions"] == {"declared": 2, "proven": 2, "not_proven": []}
    assert (
        result["reachability"]["scenes_confirmed"] == result["reachability"]["scenes"]
    )
    assert result["reachability"]["unconfirmed"] == 0
    assert "search_stopped" not in result["reachability"]
    assert result["endings"] == ["home_knight", "home_squire"]
    assert result["routes"]["home_squire"]["choices"] == [2, 2, 2, 3, 1]
    assert result["witnesses"] == [str(root / WITNESS_FILE)]
    assert result["scenes_total_on_their_own"] > 0
    # Every count is explained.
    assert "scenes_left_to_regions:" in result["legend"]
    assert "arrival_states:" in result["legend"]
    assert "against" not in result


def test_a_quick_regions_check_points_at_checking_one_region(tmp_path: Path) -> None:
    result = tools.check_story(str(_fair(tmp_path / "fair")))
    assert result["mode"] == "regions"
    assert any("region=<its entry scene id>" in s for s in result["next_steps"])


def test_witnesses_can_be_passed_as_files_or_directories(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    folder = tmp_path / WITNESS_DIR
    folder.mkdir()
    shutil.copy(WITNESSES, folder / "endings.json")
    result = tools.check_story(str(root), depth="full", witnesses=[str(folder)])
    assert result["witnesses"] == [str(folder)]
    assert result["reachability"]["unconfirmed"] == 0
    shutil.move(folder, root / WITNESS_DIR)
    found = tools.check_story(str(root), depth="full")
    assert found["witnesses"] == [str(root / WITNESS_DIR)]


@pytest.mark.parametrize(
    ("content", "said"),
    [(None, "no witness file at"), ("{}", "cannot read the witnesses at")],
)
def test_a_bad_witness_path_is_an_argument_problem(
    tmp_path: Path, content: str | None, said: str
) -> None:
    root = _fair(tmp_path / "fair")
    witness = tmp_path / "w.json"
    if content is not None:
        witness.write_text(content, "utf-8")
    result = tools.check_story(str(root), depth="full", witnesses=[str(witness)])
    assert result["ok"] is False
    assert said in result["error"]


def test_the_search_budget_answers_instead_of_hanging(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.check_story(str(root), depth="full", max_states=1)
    assert result["truncated"] is True
    assert "spent its budget" in result["reachability"]["search_stopped"]
    assert result["regions"]["not_proven"]
    assert {"id", "proven", "arrival_states", "scenes", "states"} <= set(
        result["regions"]["not_proven"][0]
    )
    assert "region-truncated" in codes(result)


def test_a_finding_carries_its_state_and_route(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    # The herald only knights: a first win strands the squire there.
    del scenes["herald"]["choices"][1:]
    # And the road home needs a knight.
    scenes["road"]["choices"].pop(1)
    _save(root, scenes)
    result = tools.check_story(str(root), depth="full")
    [softlock] = [p for p in result["problems"] if p["code"] == "region-softlock"]
    assert softlock["state"] == {"flag t_squire": "unset", "var wins": "0"}
    assert softlock["route"] == [0, 0]
    quick = tools.check_story(str(root))
    [gap] = [p for p in quick["problems"] if p["code"] == "not-total"]
    assert gap["state"] == {"flag t_knight": "unset"}
    assert "route" not in gap


def test_quick_and_full_findings_are_not_repeated(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    scenes["shrine"]["region"]["reads"]["flags"] = ["t_knight"]
    _save(root, scenes)
    result = tools.check_story(str(root), depth="full")
    unused = [p for p in result["problems"] if p["code"] == "region-unused-read"]
    assert len(unused) == 1


def test_against_a_skeleton_reads_it_as_a_contract(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    skeleton = _fair(tmp_path / "skeleton")
    scenes = _scenes(skeleton)
    scenes["gate"]["art"] = "not_drawn"  # a contract needs no art
    _save(skeleton, scenes)
    result = tools.check_story(str(root), depth="full", against=str(skeleton))
    assert result["verdict"] == "clean", result["problems"]
    assert result["against"] == str(skeleton)
    missing = tools.check_story(str(root), depth="full", against=str(tmp_path / "none"))
    assert missing["ok"] is False
    broken = _fair(tmp_path / "broken")
    scenes = _scenes(broken)
    scenes["gate"]["choices"][0]["goto"] = "nowhere"
    _save(broken, scenes)
    refused = tools.check_story(str(root), depth="full", against=str(broken))
    assert "the skeleton at" in refused["error"]
    assert "does not load" in refused["error"]


def test_a_whole_story_says_it_ignored_against_and_witnesses(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    meta = json.loads((root / "meta.json").read_text())
    del meta["check"]
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    result = tools.check_story(
        str(root), depth="full", witnesses=[str(WITNESSES)], against=str(root)
    )
    assert result["mode"] == "whole"
    assert "were not used" in result["note"]
    plain = tools.check_story(str(root), depth="full")
    assert "note" not in plain


# --------------------------------------------------------------------------- #
# One region alone
# --------------------------------------------------------------------------- #


def test_one_region_alone(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    result = tools.check_story(str(root), region="lists")
    assert result["verdict"] == "clean", result["problems"]
    region = result["region"]
    assert region["id"] == "lists" and region["proven"] is True
    assert region["members"] == ["herald", "joust", "lists"]
    assert region["exits"] == ["gate"]
    assert "arrival_states:" in region["legend"]
    assert "row" not in region
    assert result["reachability"]["scenes"] == 3
    assert "contract" not in result
    assert "unwritten_scenes_treated_as_endings" not in result
    assert "region='lists'" not in result["next_steps"][0]
    assert "is proven" in result["next_steps"][0]


def test_one_region_of_a_whole_story_and_of_a_draft(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    meta = json.loads((root / "meta.json").read_text())
    del meta["check"]
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    scenes = _scenes(root)
    # Another author's scenes are not written yet; this region still checks.
    scenes["road"]["choices"][0]["goto"] = "unwritten_knight"
    scenes["shrine"]["region"]["exits"].append("unwritten_exit")
    scenes["gate"]["art"] = "not_drawn"
    _save(root, scenes)
    result = tools.check_story(str(root), region="shrine")
    assert result["mode"] == "regions"
    assert result["unwritten_scenes_treated_as_endings"] == [
        "unwritten_exit",
        "unwritten_knight",
    ]
    assert result["region"]["proven"] is True


def test_a_region_in_a_row_names_its_row_and_contract(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    scenes["herald"]["region"] = {"exits": ["gate"], "row": "lists"}
    scenes["lists"]["region"]["exits"].append("herald")
    _save(root, scenes)
    skeleton = _fair(tmp_path / "skeleton")
    result = tools.check_story(str(root), region="herald", against=str(skeleton))
    assert result["region"]["row"] == "lists"
    assert result["contract"] == "row 'lists' matches the skeleton's stub exactly"
    new = tools.check_story(str(skeleton), region="shrine", against=str(root))
    assert new["contract"].startswith("row 'shrine' matches")
    del scenes["shrine"]["region"]
    _save(root, scenes)
    fresh = tools.check_story(str(skeleton), region="shrine", against=str(root))
    assert "the skeleton has no region 'shrine'" in fresh["contract"]


def test_a_row_member_the_story_lost_is_named_from_either_member(
    tmp_path: Path,
) -> None:
    # The skeleton's row 'lists' has 'herald'; the story dropped it.
    skeleton = _fair(tmp_path / "skeleton")
    scenes = _scenes(skeleton)
    scenes["herald"]["region"] = {"exits": ["gate"], "row": "lists"}
    scenes["lists"]["region"]["exits"].append("herald")
    _save(skeleton, scenes)
    root = _fair(tmp_path / "fair", witnessed=True)
    result = tools.check_story(str(root), region="lists", against=str(skeleton))
    assert "differs from the skeleton's stub" in result["contract"]
    [lost] = [p for p in result["problems"] if p["code"] == "contract-region-missing"]
    assert lost["scene"] == "herald"
    named = tools.check_story(str(root), region="herald", against=str(skeleton))
    assert named["ok"] is False
    assert "but the skeleton declares one there" in named["error"]
    assert "read_scene(path=<the skeleton>)" in named["next_steps"][0]
    # Without a skeleton to ask, it is an ordinary unknown region.
    plain = tools.check_story(str(root), region="herald")
    assert "skeleton" not in plain["error"]


def test_a_region_that_breaks_its_contract(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    skeleton = _fair(tmp_path / "skeleton")
    scenes = _scenes(root)
    scenes["joust"]["choices"][1]["effect"] = {}
    _save(root, scenes)
    result = tools.check_story(str(root), region="lists", against=str(skeleton))
    assert "differs from the skeleton's stub" in result["contract"]
    assert any(c.startswith("contract-") for c in codes(result))
    assert "region='lists'" in result["next_steps"][0]


def test_an_unknown_region_suggests_close_ones(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.check_story(str(root), region="list")
    assert result["ok"] is False
    assert "Did you mean: lists" in result["error"]
    none = tools.check_story(str(root), region="zzz")
    assert "Did you mean" not in none["error"]


def test_one_region_of_a_story_with_no_start(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    meta = json.loads((root / "meta.json").read_text())
    meta["start"] = "gone"
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    result = tools.check_story(str(root), region="lists")
    assert result["verdict"] == "errors"
    assert codes(result) == ["missing-start"]


def test_a_narrowed_full_check_keeps_its_own_regions(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.check_story(str(root), depth="full", max_states=1, prefix="l")
    assert result["regions"]["in_scope"] == 1
    assert [r["id"] for r in result["regions"]["not_proven"]] == ["lists"]


def test_a_regions_check_walks_past_errors_but_not_a_broken_graph(
    tmp_path: Path,
) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    # A side entry into the lists is an error, but the shrine is still proved.
    scenes["shrine"]["choices"].append({"label": "x", "goto": "joust"})
    _save(root, scenes)
    result = tools.check_story(str(root), depth="full")
    assert "region-side-entry" in codes(result)
    assert result["regions"]["declared"] == 2
    scenes["gate"]["choices"][0]["goto"] = "unwritten"
    _save(root, scenes)
    blocked = tools.check_story(str(root), depth="full")
    assert "regions" not in blocked
    assert "dangling-goto" in codes(blocked)


def test_a_narrowed_regions_check_proves_only_its_part(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    scenes["shrine"]["region"]["reads"]["flags"] = ["t_knight"]  # unused read
    scenes["orphan"] = {"text": "Nobody comes here."}
    _save(root, scenes)
    result = tools.check_story(str(root), depth="full", prefix="shr")
    assert result["regions"] == {
        "proven": 1,
        "not_proven": [],
        "in_scope": 1,
        "declared": 2,
    }
    assert result["reachability"]["scenes"] == 1
    # The quick pass and the walk both find the unused read: it is listed once.
    assert codes(result) == ["region-unused-read"]
    assert result["elsewhere"] == ["warning unreachable-scene in scene 'orphan'"]
    assert result["warnings_elsewhere"] == 1


def test_one_region_leaves_other_regions_broken_witnesses_out(
    tmp_path: Path,
) -> None:
    root = _fair(tmp_path / "fair", witnessed=True)
    scenes = _scenes(root)
    scenes["joust"]["choices"][0]["goto"] = "cheer"
    scenes["cheer"] = {
        "text": "Cheers.",
        "choices": [{"label": "on", "goto": "herald"}],
    }
    _save(root, scenes)
    shrine = tools.check_story(str(root), region="shrine")
    assert shrine["verdict"] == "clean"
    assert shrine["witnesses_broken_elsewhere"] == 1
    assert shrine["route_to_entry"]
    assert any("repair_witnesses" in s for s in shrine["next_steps"])
    lists = tools.check_story(str(root), region="lists")
    assert "witnesses_broken_elsewhere" not in lists
    assert codes(lists) == ["witness-broken"]


def test_one_region_says_nothing_of_a_route_it_did_not_find(tmp_path: Path) -> None:
    root = _fair(tmp_path / "fair")
    result = tools.check_story(str(root), region="lists", max_states=1)
    assert "route_to_entry" not in result
    assert not any("play_path" in s for s in result["next_steps"])
