"""Answers stay small on a large story: summaries, pages, short routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanorpg_mcp import tools
from nanorpg_mcp.checking import ROUTE_STEPS
from nanorpg_mcp.paging import PAGE_KEYS, PAGE_PROBLEMS, PAGE_SCENES, page_of
from nanorpg_mcp.playtest import FULL_STEPS

#: Rooms in the long corridor: more than a page of scenes and of keys.
ROOMS = PAGE_KEYS + 5


def _corridor(root: Path, *, orphans: int = 0, endings: int = 1) -> str:
    """A corridor of ROOMS rooms, each setting its own flag (one key each),
    ``orphans`` scenes nothing links to, and ``endings`` exits at the start."""
    scenes: dict[str, Any] = {}
    exits = [{"label": f"leave {n}", "goto": f"x_end{n}"} for n in range(endings)]
    for n in range(ROOMS):
        nxt = f"a_room{n + 1}" if n + 1 < ROOMS else "x_end0"
        scenes[f"a_room{n}"] = {
            "text": f"Room {n}.",
            "choices": [
                {"label": "on", "goto": nxt, "effect": {"flags": {f"f{n}": True}}},
                *(exits if n == 0 else []),
            ],
        }
    for n in range(endings):
        scenes[f"x_end{n}"] = {"text": "The end."}
    for n in range(orphans):
        scenes[f"z_orphan{n}"] = {"text": "Nobody comes here."}
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    meta = {
        "title": "T",
        "start": "a_room0",
        "terms": {"who": {"cases": [{"if": {"all": ["f1"]}, "text": "Sir"}]}},
    }
    meta["terms"]["who"]["else"] = "you"
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    return str(root)


def test_a_page_says_where_it_is() -> None:
    assert page_of([1, 2, 3], 2, 2) == (
        [3],
        {"page": 2, "pages": 2, "showing": "3-3 of 3"},
    )
    assert page_of([], 1, 2) == ([], {"page": 1, "pages": 1, "showing": "none of 0"})


def test_a_large_story_asked_for_whole_answers_with_a_summary(tmp_path: Path) -> None:
    result = tools.story_overview(_corridor(tmp_path / "s"))
    assert "scenes" not in result and "state" not in result
    summary = result["summary"]
    assert summary["scenes"] == ROOMS + 1
    assert summary["by_prefix"] == {"a_": ROOMS, "x_": 1}
    assert summary["by_file"] == {"scenes/s.json": ROOMS + 1}
    assert summary["keys"] == {"flags": ROOMS, "items": 0, "vars": 0}
    assert summary["endings"] == 1
    assert "too many to list at once" in result["next_steps"][0]
    assert result["terms"] == {"who": "Sir | else you"}


def test_a_large_story_pages_its_scenes_and_keys(tmp_path: Path) -> None:
    root = _corridor(tmp_path / "s")
    scenes = ROOMS + 1
    pages = -(-scenes // PAGE_SCENES)
    assert pages > 2 and -(-ROOMS // PAGE_KEYS) == 2
    first = tools.story_overview(root, page=1)
    assert len(first["scenes"]) == PAGE_SCENES
    assert len(first["state"]["flags"]) == PAGE_KEYS
    assert first["page"] == {
        "page": 1,
        "pages": pages,
        "scenes": f"1-{PAGE_SCENES} of {scenes}",
        "keys": f"1-{PAGE_KEYS} of {ROOMS}",
    }
    assert "page=2" in first["next_steps"][0]
    last = tools.story_overview(root, page=pages)
    assert len(last["scenes"]) == scenes - (pages - 1) * PAGE_SCENES
    assert last["state"]["flags"] == []
    assert last["page"]["keys"] == f"none of {ROOMS}"
    assert not any(f"page={pages + 1}" in step for step in last["next_steps"])
    past = tools.story_overview(root, page=pages + 1)
    assert past["ok"] is False
    assert "past the last page" in past["error"]
    narrowed = tools.story_overview(root, prefix="x_")
    assert "page" not in narrowed and len(narrowed["scenes"]) == 1


def test_a_long_problem_list_is_counted_and_paged(tmp_path: Path) -> None:
    root = _corridor(tmp_path / "s", orphans=PAGE_PROBLEMS + 3)
    overview = tools.story_overview(root, prefix="z_")
    assert len(overview["problems"]) == PAGE_PROBLEMS
    assert overview["problem_counts"]["unreachable-scene"] == PAGE_PROBLEMS + 3
    assert "check_story pages through them" in overview["next_steps"][-1]
    first = tools.check_story(root, prefix="z_")
    assert first["problem_counts"] == {"unreachable-scene": PAGE_PROBLEMS + 3}
    assert len(first["problems"]) == PAGE_PROBLEMS
    assert first["page"]["pages"] == 2
    assert "page=2" in first["next_steps"][0]
    second = tools.check_story(root, prefix="z_", page=2)
    assert len(second["problems"]) == 3
    assert not any("page=3" in s for s in second["next_steps"])
    assert tools.check_story(root, prefix="z_", page=3)["ok"] is False
    small = tools.check_story(root, prefix="a_room1")
    assert "page" not in small and "problem_counts" not in small


def test_only_the_shortest_routes_ride_along(tmp_path: Path) -> None:
    # x_end0 is also at the end of the corridor, but its shortest way is a step.
    root = _corridor(tmp_path / "s", endings=ROUTE_STEPS + 2)
    result = tools.check_story(root, depth="full")
    assert len(result["endings"]) == ROUTE_STEPS + 2
    assert len(result["routes"]) == ROUTE_STEPS
    assert (
        f"the shortest {ROUTE_STEPS} of {ROUTE_STEPS + 2}" in result["next_steps"][-1]
    )
    assert "play_path with to=" in result["next_steps"][-1]
    one = tools.check_story(root, depth="full", prefix="x_end11")
    assert "x_end11" in one["routes"]


def test_a_route_longer_than_the_budget_is_still_given(tmp_path: Path) -> None:
    root = tmp_path / "s"
    last = ROUTE_STEPS + 5
    scenes: dict[str, Any] = {
        f"r{n}": {
            "text": f"Room {n}.",
            "choices": [{"label": "on", "goto": f"r{n + 1}"}],
        }
        for n in range(last)
    }
    scenes[f"r{last}"] = {"text": "The end."}
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    (root / "meta.json").write_text('{"title": "T", "start": "r0"}', "utf-8")
    result = tools.check_story(str(root), depth="full")
    assert result["routes"][f"r{last}"]["choices"] == [0] * last
    assert not any("shortest" in step for step in result["next_steps"])


def test_a_long_route_lists_its_early_steps_one_line_each(tmp_path: Path) -> None:
    root = _corridor(tmp_path / "s")
    result = tools.play_path(root, [0] * (FULL_STEPS + 3))
    assert result["earlier_steps"][0] == "1: a_room0#0: 'on' -> a_room1 [effect]"
    assert len(result["earlier_steps"]) == 3
    assert len(result["steps"]) == FULL_STEPS
    assert result["steps"][0]["step"] == 4
    assert result["steps"][0]["changed"] == {"flags": {"f3": True}}
    short = tools.play_path(root, [0])
    assert "earlier_steps" not in short
