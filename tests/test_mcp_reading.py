"""story_overview and read_scene: reading a story a scene at a time."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanorpg.engine.bundle import write_bundle
from nanorpg.engine.loader import load_story
from nanorpg_mcp import reading, tools


def write_story(
    root: Path,
    scene_files: dict[str, Any],
    *,
    meta: dict[str, Any] | None = None,
    art: dict[str, str] | None = None,
) -> Path:
    """Materialise a story directory under ``root`` and return it."""
    (root / "scenes").mkdir(parents=True, exist_ok=True)
    (root / "art").mkdir(parents=True, exist_ok=True)
    for filename, content in scene_files.items():
        (root / "scenes" / filename).write_text(json.dumps(content), encoding="utf-8")
    meta = meta if meta is not None else {"title": "Test", "start": "a"}
    (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    for art_id, text in (art or {}).items():
        (root / "art" / f"{art_id}.txt").write_text(text, encoding="utf-8")
    return root


def keyed_story(root: Path) -> Path:
    """A key gates a door; state is set and read; one scene has art."""
    return write_story(
        root,
        {
            "one.json": {
                "a": {
                    "text": "A hall with a key on a hook and a locked door.",
                    "art": "hall",
                    "choices": [
                        {
                            "label": "Take the key",
                            "goto": "a",
                            "once": True,
                            "effect": {
                                "items": {"add": ["key"]},
                                "flags": {"took": True},
                                "vars": {"luck": {"inc": 1}},
                            },
                        },
                        {
                            "label": "Open the door",
                            "goto": "b",
                            "if": {
                                "items": ["key"],
                                "all": ["took"],
                                "vars": {"luck": {"gte": 1}},
                            },
                        },
                    ],
                }
            },
            "two.json": {"b": {"text": "Outside. The end."}},
        },
        art={"hall": "[ ]"},
    )


# --------------------------------------------------------------------------- #
# story_overview
# --------------------------------------------------------------------------- #


def test_overview_maps_scenes_files_and_choices(tmp_path: Path) -> None:
    result = tools.story_overview(str(keyed_story(tmp_path)))
    assert result["ok"] is True
    assert (result["title"], result["start"], result["addons"]) == ("Test", "a", [])
    hall, outside = result["scenes"]
    assert hall["file"] == "scenes/one.json"
    assert hall["choices"] == [
        "0: 'Take the key' -> a [once, effect]",
        "1: 'Open the door' -> b [if]",
    ]
    assert "ending" not in hall
    assert outside == {
        "id": "b",
        "file": "scenes/two.json",
        "text": "Outside. The end.",
        "ending": True,
    }
    assert result["art"] == ["hall"]


def test_overview_lists_where_each_piece_of_state_is_set_and_read(
    tmp_path: Path,
) -> None:
    state = tools.story_overview(str(keyed_story(tmp_path)))["state"]
    expected = {"set_by": ["a#0"], "read_by": ["a#1"]}
    assert state == {
        "flags": [{"name": "took", **expected}],
        "items": [{"name": "key", **expected}],
        "vars": [{"name": "luck", **expected}],
    }


def test_overview_previews_long_text_at_a_word(tmp_path: Path) -> None:
    long_text = "word " * 40
    story = write_story(tmp_path, {"s.json": {"a": {"text": long_text}}})
    preview = tools.story_overview(str(story))["scenes"][0]["text"]
    assert preview.endswith("word...")
    assert len(preview) <= reading.PREVIEW_CHARS + 3


def test_overview_reads_a_draft_and_names_scenes_to_write(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {
                    "text": "A",
                    "choices": [
                        {"label": "x", "goto": "later"},
                        {"label": "y", "goto": "later"},
                    ],
                }
            }
        },
    )
    result = tools.story_overview(str(story))
    assert result["ok"] is True
    assert result["next_steps"][0].startswith("Scene 'later' is linked but not")
    assert "Fix the errors" in result["next_steps"][1]
    assert [p["code"] for p in result["problems"]] == ["dangling-goto"] * 2


def test_overview_of_a_bundle_has_no_files(tmp_path: Path) -> None:
    bundle = tmp_path / "s.nanostory"
    write_bundle(load_story(keyed_story(tmp_path / "src")), bundle)
    scenes = tools.story_overview(str(bundle))["scenes"]
    assert all("file" not in scene for scene in scenes)


def broken_story(root: Path) -> Path:
    """One good scene and one that does not parse, in a story that cannot load."""
    return write_story(
        root,
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"txt": "B"},
            }
        },
    )


def test_overview_of_a_story_that_does_not_parse_lists_scenes_as_written(
    tmp_path: Path,
) -> None:
    result = tools.story_overview(str(broken_story(tmp_path)))
    assert result["ok"] is True
    assert result["parses"] is False
    assert result["scenes"] == [
        {"id": "a", "file": "scenes/s.json", "parses": True},
        {"id": "b", "file": "scenes/s.json", "parses": False},
    ]
    assert result["problems"][0]["message"].endswith("(did you mean 'text'?)")
    assert "read_scene" in result["next_steps"][0]


def test_read_scene_shows_a_broken_scene_as_written(tmp_path: Path) -> None:
    result = tools.read_scene(str(broken_story(tmp_path)), "b")
    assert result["ok"] is True
    assert result["parses"] is False
    assert result["scene"] == {"txt": "B"}
    assert result["file"] == "scenes/s.json"
    assert [p["scene"] for p in result["problems"]] == ["b"]
    assert result["next_steps"][0].startswith("The story does not load yet")


def test_read_scene_of_a_good_scene_in_a_broken_story(tmp_path: Path) -> None:
    result = tools.read_scene(str(broken_story(tmp_path)), "a")
    assert result["parses"] is True
    assert result["problems"] == []
    assert "other scenes" in result["next_steps"][0]


def test_read_scene_in_a_broken_story_still_suggests_ids(tmp_path: Path) -> None:
    result = tools.read_scene(str(broken_story(tmp_path)), "bb")
    assert result["ok"] is False
    assert "Did you mean: b" in result["error"]


def test_a_broken_bundle_is_refused_not_read_raw(tmp_path: Path) -> None:
    bundle = tmp_path / "s.nanostory"
    bundle.write_text('{"nanorpg_story": 1, "title": 5}', encoding="utf-8")
    assert tools.story_overview(str(bundle))["ok"] is False
    assert tools.read_scene(str(bundle), "a")["ok"] is False


# --------------------------------------------------------------------------- #
# read_scene
# --------------------------------------------------------------------------- #


def test_read_scene_returns_the_scene_as_authored(tmp_path: Path) -> None:
    result = tools.read_scene(str(keyed_story(tmp_path)), "a")
    assert result["ok"] is True
    assert result["file"] == "scenes/one.json"
    assert result["scene"]["choices"][1]["if"]["items"] == ["key"]
    assert result["art_text"] == "[ ]"
    assert result["is_start"] is True
    assert result["is_ending"] is False
    # The key choice loops back to the hall itself.
    assert result["linked_from"] == ["a#0: 'Take the key' -> a [once, effect]"]
    assert result["next_steps"][-1].startswith("To change this scene")


def test_read_scene_shows_every_link_into_an_ending(tmp_path: Path) -> None:
    result = tools.read_scene(str(keyed_story(tmp_path)), "b")
    assert result["is_ending"] is True
    assert result["is_start"] is False
    assert "art_text" not in result
    assert result["linked_from"] == ["a#1: 'Open the door' -> b [if]"]


def test_read_scene_of_a_bundle_names_no_file(tmp_path: Path) -> None:
    bundle = tmp_path / "s.nanostory"
    write_bundle(load_story(keyed_story(tmp_path / "src")), bundle)
    result = tools.read_scene(str(bundle), "b")
    assert result["ok"] is True
    assert "file" not in result


def test_read_scene_names_unwritten_targets(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "choices": [{"label": "x", "goto": "z"}]}}},
    )
    steps = tools.read_scene(str(story), "a")["next_steps"]
    assert steps[0] == (
        "Scene 'z' (choice 0) is not written yet: write it with write_scene."
    )


def test_read_scene_suggests_close_ids(tmp_path: Path) -> None:
    result = tools.read_scene(str(keyed_story(tmp_path)), "aa")
    assert result["ok"] is False
    assert "Did you mean: a" in result["error"]
    assert "story_overview" in result["next_steps"][0]


def test_read_scene_without_close_ids_says_so_plainly(tmp_path: Path) -> None:
    result = tools.read_scene(str(keyed_story(tmp_path)), "zzzzzz")
    assert result["error"] == "no scene 'zzzzzz' in this story."


# --------------------------------------------------------------------------- #
# scene_files
# --------------------------------------------------------------------------- #


def test_scene_files_skips_what_it_cannot_read(tmp_path: Path) -> None:
    root = write_story(tmp_path, {"a.json": {"x": {"text": "X"}}})
    (root / "scenes" / "broken.json").write_text("{ nope", encoding="utf-8")
    (root / "scenes" / "list.json").write_text("[1]", encoding="utf-8")
    (root / "scenes" / "again.json").write_text('{"x": {}}', encoding="utf-8")
    # The first file (by name) to define an id is the one reported.
    assert reading.scene_files(root) == {"x": "scenes/a.json"}


def test_scene_files_of_a_non_directory_is_empty(tmp_path: Path) -> None:
    assert reading.scene_files(tmp_path / "nothing") == {}


def test_overview_shows_the_starting_state_as_a_setter(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={
            "title": "T",
            "start": "a",
            "initial": {"flags": ["brave"], "items": ["key"], "vars": {"gold": 5}},
        },
    )
    result = tools.story_overview(str(story))
    assert result["initial"] == {
        "flags": ["brave"],
        "items": ["key"],
        "vars": {"gold": 5},
    }
    started = {"set_by": ["(start)"], "read_by": []}
    assert result["state"] == {
        "flags": [{"name": "brave", **started}],
        "items": [{"name": "key", **started}],
        "vars": [{"name": "gold", **started}],
    }


def test_read_scene_cuts_a_long_list_of_links_into_it(tmp_path: Path) -> None:
    from nanorpg_mcp.reading import LINKS_SHOWN

    scenes = {
        f"s{n}": {"text": "x", "choices": [{"label": "go", "goto": "hub"}]}
        for n in range(LINKS_SHOWN + 2)
    }
    scenes["hub"] = {"text": "The hub."}
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    meta = {"title": "T", "start": "s0"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), "utf-8")
    result = tools.read_scene(str(tmp_path), "hub")
    assert len(result["linked_from"]) == LINKS_SHOWN
    assert result["linked_from_count"] == LINKS_SHOWN + 2
    assert "linked_from_count" not in tools.read_scene(str(tmp_path), "s0")
