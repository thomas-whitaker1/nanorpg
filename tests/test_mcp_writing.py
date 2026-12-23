"""The write tools: parse before writing, write atomically, check after."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.bundle import write_bundle
from nanorpg.engine.loader import load_story
from nanorpg_mcp import tools, writing


def fresh(tmp_path: Path) -> Path:
    """A new starter story (porch -> cellar/home) to write into."""
    root = tmp_path / "tale"
    assert tools.new_story(str(root))["ok"] is True
    return root


def scenes_in(root: Path, file: str = "story") -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (root / "scenes" / f"{file}.json").read_text(encoding="utf-8")
    )
    return data


# --------------------------------------------------------------------------- #
# The atomic write underneath every tool
# --------------------------------------------------------------------------- #


def test_write_json_writes_indented_json_with_a_trailing_newline(
    tmp_path: Path,
) -> None:
    target = tmp_path / "x.json"
    writing.write_json(target, {"a": [1]})
    assert target.read_bytes() == b'{\n  "a": [\n    1\n  ]\n}\n'


def test_a_failed_write_leaves_the_old_file_and_no_temp_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "x.json"
    target.write_text("old", encoding="utf-8")

    def refuse(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        writing.write_json(target, {"new": True})
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_a_briefly_refused_move_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On Windows another process holding the file open refuses the
    # rename for a moment (WinError 5); the write waits and tries again.
    target = tmp_path / "x.json"
    target.write_text("old", encoding="utf-8")
    real = os.replace
    refusals = iter([True, True])
    pauses: list[float] = []

    def flaky(src: str, dst: str) -> None:
        if next(refusals, False):
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(writing.time, "sleep", pauses.append)
    writing.write_json(target, {"new": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": True}
    assert pauses == [writing.REPLACE_PAUSE, writing.REPLACE_PAUSE * 2]
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_a_move_refused_every_time_gives_up_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "x.json"
    target.write_text("old", encoding="utf-8")
    tries: list[str] = []

    def locked(src: str, dst: str) -> None:
        tries.append(dst)
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(os, "replace", locked)
    monkeypatch.setattr(writing.time, "sleep", lambda _s: None)
    with pytest.raises(PermissionError):
        writing.write_json(target, {"new": True})
    assert len(tries) == writing.REPLACE_TRIES
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


# --------------------------------------------------------------------------- #
# write_scene
# --------------------------------------------------------------------------- #


def test_a_rewrite_keeps_the_scene_region_unless_told_to_drop_it(
    tmp_path: Path,
) -> None:
    # A stub filled in prose must not lose its region unsaid.
    root = fresh(tmp_path)
    tools.set_story_info(str(root), check="regions")
    stub = {"exits": ["porch"], "reads": {"items": ["lantern"]}}
    up = [{"label": "Up", "goto": "porch"}]
    tools.write_scene(str(root), "cellar", "Stub.", choices=up, region=stub)
    kept = tools.write_scene(str(root), "cellar", "Damp stone.", choices=up)
    assert kept["kept"] == ["region"]
    assert scenes_in(root)["cellar"]["region"] == stub
    both = tools.write_scene(
        str(root), "cellar", "x", choices=up, region=stub, remove_region=True
    )
    assert both["ok"] is False
    assert "not both" in both["error"]
    dropped = tools.write_scene(
        str(root), "cellar", "Damp stone.", choices=up, remove_region=True
    )
    assert "kept" not in dropped
    assert "region" not in scenes_in(root)["cellar"]
    # A scene with no region to keep keeps nothing.
    assert "kept" not in tools.write_scene(str(root), "cellar", "Stone.", choices=up)


def test_write_scene_creates_a_scene_and_lists_what_to_write_next(
    tmp_path: Path,
) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(
        str(root),
        "garden",
        "A walled garden.",
        choices=[
            {"label": "Climb the wall", "goto": "orchard"},
            {"label": "Back", "goto": "porch", "if": {"items": ["lantern"]}},
        ],
    )
    assert result["ok"] is True
    assert (result["action"], result["file"]) == ("created", "scenes/story.json")
    assert result["next_steps"] == ["Write scene 'orchard' next: a choice links to it."]
    assert scenes_in(root)["garden"]["choices"][1]["if"] == {"items": ["lantern"]}


def test_write_scene_replaces_in_place_keeping_the_file_order(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(str(root), "cellar", "A new cellar. The end.")
    assert result["action"] == "replaced"
    assert list(scenes_in(root)) == ["porch", "cellar", "home"]
    assert scenes_in(root)["cellar"] == {"text": "A new cellar. The end."}
    assert result["next_steps"][0].startswith("Nothing is waiting")
    assert result["saved"] is True
    assert result["story"] == {
        "errors_elsewhere": 0,
        "warnings_elsewhere": 0,
        "elsewhere": [],
        "unwritten_scenes": [],
    }


def test_write_scene_writes_nothing_when_the_scene_is_invalid(
    tmp_path: Path,
) -> None:
    root = fresh(tmp_path)
    before = (root / "scenes" / "story.json").read_bytes()
    result = tools.write_scene(
        str(root),
        "bad",
        "Café",
        choices=[{"label": "x", "goto": "porch", "if": {"vars": {"g": {"gte": "3"}}}}],
    )
    assert result["ok"] is False
    assert [(p["scene"], p.get("choice")) for p in result["problems"]] == [
        ("bad", None),  # the text, then the choice: authored order
        ("bad", 0),
    ]
    assert "topic='conditions'" in result["problems"][1]["fix"]
    assert result["problems"][0]["fix"].startswith("Replace that character")
    assert (root / "scenes" / "story.json").read_bytes() == before


def test_write_scene_with_art_and_an_ending(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    assert tools.write_art(str(root), "moon", " ( )")["ok"] is True
    tools.write_scene(str(root), "home", "Home. The end.", art="moon", choices=[])
    assert scenes_in(root)["home"] == {"text": "Home. The end.", "art": "moon"}


def test_write_scene_puts_a_new_scene_in_the_named_file(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(str(root), "attic", "Dusty.", file="act2.json")
    assert result["file"] == "scenes/act2.json"
    assert scenes_in(root, "act2") == {"attic": {"text": "Dusty."}}


def test_write_scene_refuses_to_move_a_scene_between_files(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(str(root), "home", "Home.", file="act2")
    assert result["ok"] is False
    assert "already lives in scenes/story.json" in result["error"]


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", "sp ace"])
def test_write_scene_refuses_a_file_name_that_could_escape(
    tmp_path: Path, bad: str
) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(str(root), "attic", "Dusty.", file=bad)
    assert result["ok"] is False
    assert "letters, digits" in result["error"]


def test_write_scene_files_a_new_scene_beside_the_start(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    tools.write_scene(str(root), "attic", "Dusty.", file="act2")
    # Two files now: an unplaced new scene goes where the start scene lives.
    assert tools.write_scene(str(root), "loft", "Hay.")["file"] == "scenes/story.json"


def test_write_scene_falls_back_to_a_default_file(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    tools.write_scene(str(root), "attic", "Dusty.", file="act2")
    tools.set_story_info(str(root), start="nowhere")
    assert tools.write_scene(str(root), "loft", "Hay.")["file"] == "scenes/story.json"
    (root / "scenes" / "story.json").unlink()
    assert tools.write_scene(str(root), "den", "Den.")["file"] == "scenes/act2.json"


def test_write_scene_refuses_to_clobber_a_file_it_cannot_read(
    tmp_path: Path,
) -> None:
    root = fresh(tmp_path)
    (root / "scenes" / "act2.json").write_text("{ broken", encoding="utf-8")
    result = tools.write_scene(str(root), "attic", "Dusty.", file="act2")
    assert result["ok"] is False
    assert "act2.json: invalid JSON" in result["problems"][0]["message"]
    assert (root / "scenes" / "act2.json").read_text(encoding="utf-8") == "{ broken"


def test_a_write_reports_another_broken_file_without_failing(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    (root / "scenes" / "zz.json").write_text('{"x": {"txt": 1}}', encoding="utf-8")
    result = tools.write_scene(str(root), "home", "Home again.")
    assert result["ok"] is True  # the write landed
    assert result["problems"] == []  # nothing wrong with 'home' itself
    assert result["story"]["errors_elsewhere"] == 1
    assert "1 error(s) elsewhere" in result["next_steps"][0]


def test_write_scene_refuses_a_bundle(tmp_path: Path) -> None:
    bundle = tmp_path / "s.nanostory"
    write_bundle(load_story(fresh(tmp_path)), bundle)
    result = tools.write_scene(str(bundle), "a", "A.")
    assert result["ok"] is False
    assert "story directories only" in result["error"]


def test_write_scene_refuses_a_folder_that_is_not_a_story(tmp_path: Path) -> None:
    result = tools.write_scene(str(tmp_path), "a", "A.")
    assert result["ok"] is False
    assert "no meta.json" in result["error"]


# --------------------------------------------------------------------------- #
# delete_scene
# --------------------------------------------------------------------------- #


def test_delete_scene_reports_links_left_dangling(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.delete_scene(str(root), "home")
    assert result["ok"] is True
    assert result["action"] == "deleted"
    assert "home" not in scenes_in(root)
    assert result["next_steps"] == ["Write scene 'home' next: a choice links to it."]
    # A link left dangling is pending work, not an error in the answer.
    assert result["problems"] == []
    assert result["story"]["unwritten_scenes"] == ["home"]


def test_delete_scene_refuses_the_start(tmp_path: Path) -> None:
    result = tools.delete_scene(str(fresh(tmp_path)), "porch")
    assert result["ok"] is False
    assert "set_story_info" in result["next_steps"][0]


def test_delete_scene_refuses_an_unknown_scene(tmp_path: Path) -> None:
    result = tools.delete_scene(str(fresh(tmp_path)), "ghost")
    assert result["ok"] is False
    assert "story_overview" in result["next_steps"][0]


def test_delete_scene_takes_a_list_across_files(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    tools.write_scene(str(root), "attic", "Dust.", file="upstairs")
    result = tools.delete_scene(str(root), ["attic", "home", "attic"])
    assert result["ok"] is True
    assert result["scene_ids"] == ["attic", "home"]
    assert result["files"] == ["scenes/story.json", "scenes/upstairs.json"]
    assert scenes_in(root, "upstairs") == {}
    assert "home" not in scenes_in(root)
    assert result["story"]["unwritten_scenes"] == ["home"]


@pytest.mark.parametrize(
    ("ids", "said"),
    [([], "no scene to delete"), (["home", "ghost"], "no scene 'ghost'")],
)
def test_delete_scene_with_a_bad_list_deletes_nothing(
    tmp_path: Path, ids: list[str], said: str
) -> None:
    root = fresh(tmp_path)
    result = tools.delete_scene(str(root), ids)
    assert result["ok"] is False
    assert said in result["error"]
    assert "home" in scenes_in(root)


def test_an_unwritten_region_exit_is_pending_work_not_a_problem(
    tmp_path: Path,
) -> None:
    root = fresh(tmp_path)
    tools.set_story_info(str(root), check="regions")
    result = tools.write_scene(
        str(root),
        "cellar",
        "Dark.",
        choices=[{"label": "up", "goto": "porch"}],
        region={"exits": ["porch", "vault"]},
    )
    assert "region-missing-exit" not in [p["code"] for p in result["problems"]]
    assert "vault" in result["story"]["unwritten_scenes"]
    assert "region-missing-exit" not in str(result["story"]["elsewhere"])


# --------------------------------------------------------------------------- #
# write_art
# --------------------------------------------------------------------------- #


def test_write_art_creates_then_replaces(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    shutil_art = root / "art"
    shutil_art.rmdir()  # the tool makes the folder if it is missing
    first = tools.write_art(str(root), "sun", " \\|/\n -o-\n\n")
    assert (first["action"], first["file"]) == ("created", "art/sun.txt")
    assert (root / "art" / "sun.txt").read_text(encoding="utf-8") == " \\|/\n -o-\n"
    # Nothing names it yet -- normal mid-draft, so it is neither a problem of
    # the write nor counted elsewhere (check_story still reports it).
    assert first["problems"] == []
    assert first["story"]["warnings_elsewhere"] == 0
    assert "unreferenced-art" in str(tools.check_story(str(root))["problems"])
    assert tools.write_art(str(root), "sun.txt", "o")["action"] == "replaced"


def test_write_art_warns_about_wide_lines(tmp_path: Path) -> None:
    result = tools.write_art(str(fresh(tmp_path)), "wide", "ok\n" + "x" * 71)
    wide = [p for p in result["problems"] if p["code"] == "wide-art"]
    assert wide[0]["message"] == "art 'wide' line(s) 2 are wider than 70 columns"


def test_write_art_refuses_non_ascii(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_art(str(root), "snow", "❄")
    assert result["ok"] is False
    assert not (root / "art" / "snow.txt").exists()


# --------------------------------------------------------------------------- #
# set_story_info
# --------------------------------------------------------------------------- #


def test_set_story_info_changes_only_what_is_passed(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.set_story_info(
        str(root),
        title="Night",
        addons=["undo", {"name": "status", "items": True}],
    )
    assert result["ok"] is True
    assert result["changed"] == ["title", "addons"]
    assert result["now_set"] == ["addons", "start", "title"]
    assert json.loads((root / "meta.json").read_text("utf-8")) == {
        "title": "Night",
        "start": "porch",
        "addons": ["undo", {"name": "status", "items": True}],
    }
    cleared = tools.set_story_info(str(root), addons=[])
    assert "addons" not in cleared["now_set"]


def test_set_story_info_reports_a_start_that_does_not_exist(tmp_path: Path) -> None:
    result = tools.set_story_info(str(fresh(tmp_path)), start="cellar_door")
    assert result["ok"] is True
    assert result["problems"][0]["code"] == "missing-start"
    assert result["next_steps"][0].startswith("Fix the problems listed here")


def test_set_story_info_checks_addons_before_writing(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.set_story_info(str(root), addons=["undo", "fly"])
    assert result["ok"] is False
    assert "unknown addon 'fly'" in result["problems"][0]["message"]
    assert "addons" not in json.loads((root / "meta.json").read_text("utf-8"))


def test_set_story_info_needs_something_to_change(tmp_path: Path) -> None:
    result = tools.set_story_info(str(fresh(tmp_path)))
    assert result["ok"] is False
    assert result["error"] == "nothing to change"


def test_a_rejected_write_points_at_the_topics_it_got_wrong(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_scene(
        str(root),
        "bad",
        "Bad.",
        choices=[
            {"label": "a", "goto": "porch", "if": {"vars": {"g": {"gte": "3"}}}},
            {"label": "b", "goto": "porch", "effect": {"vars": {"g": {"inc": "1"}}}},
        ],
    )
    # Pointers, not the sections themselves, which outweighed the answer.
    condition, effect = result["problems"]
    assert "get_reference(topic='conditions')" in condition["fix"]
    assert "get_reference(topic='effects')" in effect["fix"]
    assert "reference" not in result


# --------------------------------------------------------------------------- #
# new_story templates
# --------------------------------------------------------------------------- #


def test_the_starter_answer_names_its_scenes_and_how_to_replace_them(
    tmp_path: Path,
) -> None:
    result = tools.new_story(str(tmp_path / "s"))
    assert (result["template"], result["start"]) == ("starter", "porch")
    assert result["scenes"] == ["porch", "cellar", "home"]
    assert "set_story_info(start=...)" in result["next_steps"][1]


def test_a_blank_story_starts_with_no_scenes(tmp_path: Path) -> None:
    root = tmp_path / "blank"
    result = tools.new_story(str(root), title="Night", template="blank")
    assert (result["start"], result["scenes"]) == ("start", [])
    assert result["next_steps"][0].startswith("Write the start scene 'start'")
    assert json.loads((root / "meta.json").read_text("utf-8")) == {
        "title": "Night",
        "start": "start",
    }
    assert scenes_in(root) == {}
    written = tools.write_scene(str(root), "start", "The beginning.")
    assert written["file"] == "scenes/story.json"
    assert tools.check_story(str(root), depth="full")["verdict"] == "clean"


def test_a_blank_story_takes_its_start_id_and_an_untitled_default(
    tmp_path: Path,
) -> None:
    root = tmp_path / "blank"
    tools.new_story(str(root), template="blank", start="dock")
    meta = json.loads((root / "meta.json").read_text("utf-8"))
    assert meta == {"title": "Untitled", "start": "dock"}


def test_a_non_ascii_start_is_refused_before_writing(tmp_path: Path) -> None:
    root = tmp_path / "blank"
    result = tools.new_story(str(root), template="blank", start="caf\u00e9")
    assert result["ok"] is False
    assert not root.exists()


def test_an_expansion_needs_a_base(tmp_path: Path) -> None:
    result = tools.new_story(str(tmp_path / "pack"), template="expansion")
    assert result["ok"] is False
    assert "needs base" in result["error"]
    assert not (tmp_path / "pack").exists()


def test_an_expansion_pack_patches_a_base_scene_checked_against_the_base(
    tmp_path: Path,
) -> None:
    base = fresh(tmp_path)
    pack = tmp_path / "pack"
    created = tools.new_story(str(pack), template="expansion", base=str(base))
    assert created["start"] == "porch"
    assert "overlays" in created["next_steps"][-1]
    assert json.loads((pack / "meta.json").read_text("utf-8"))["title"] == (
        "The Lantern: expansion"
    )
    # Patch: '' keeps the base text; the choice is appended after the base's.
    patched = tools.write_scene(
        str(pack),
        "home",
        "",
        choices=[{"label": "Garden", "goto": "garden"}],
        base=str(base),
    )
    assert patched["problems"] == []
    assert patched["action"] == "patched the base scene"
    assert patched["appended_at"] == [0]  # 'home' is an ending: no choices yet
    assert patched["story"]["unwritten_scenes"] == ["garden"]
    tools.write_scene(str(pack), "garden", "A garden.", base=str(base))
    assert tools.check_story(str(base), overlays=[str(pack)])["verdict"] == "clean"
    preview = tools.preview_expansion(str(base), [str(pack)])
    assert preview["patches"] == ["home#0: appends 'Garden' -> garden"]


def test_a_pack_written_against_a_broken_base_still_saves(tmp_path: Path) -> None:
    base = fresh(tmp_path)
    pack = tmp_path / "pack"
    tools.new_story(str(pack), template="expansion", base=str(base))
    (base / "scenes" / "story.json").write_text("{ broken", encoding="utf-8")
    result = tools.write_scene(str(pack), "home", "", base=str(base))
    assert result["saved"] is True
    assert result["action"] == "created"  # the base cannot be read to say more


def test_the_new_story_answer_echoes_the_title(tmp_path: Path) -> None:
    result = tools.new_story(str(tmp_path / "s"), title="Dusk", template="blank")
    assert result["title"] == "Dusk"


def test_a_missing_art_fix_lists_the_art_that_exists(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    tools.write_art(str(root), "tower", "|")
    result = tools.write_scene(str(root), "home", "Home.", art="lighthouse")
    assert result["problems"][0]["code"] == "missing-art"
    assert result["problems"][0]["fix"].endswith("Art that exists: tower.")


# --------------------------------------------------------------------------- #
# set_story_info: the starting state
# --------------------------------------------------------------------------- #


def test_set_story_info_sets_and_clears_the_starting_state(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.set_story_info(
        str(root), initial={"vars": {"gold": 5}, "items": ["lantern"]}
    )
    assert result["ok"] is True
    assert result["changed"] == ["initial"]
    # The starter's pickup now adds a lantern the player already holds: legal.
    assert tools.play_path(str(root))["now"]["state"] == {
        "items": ["lantern"],
        "vars": {"gold": 5},
    }
    cleared = tools.set_story_info(str(root), initial={})
    assert "initial" not in cleared["now_set"]


def test_a_bad_starting_state_is_refused_before_writing(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.set_story_info(str(root), initial={"flags": ["a", "a"]})
    assert result["ok"] is False
    assert "more than once" in result["problems"][0]["message"]
    assert "initial" not in json.loads((root / "meta.json").read_text("utf-8"))


# --------------------------------------------------------------------------- #
# labels: relabel a scene's choices, keeping everything else
# --------------------------------------------------------------------------- #

NEW_LABELS = ["Lift the lantern.", "Descend.", "Go home."]


def test_labels_keep_the_choices_and_change_only_their_labels(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    before = scenes_in(root)["porch"]["choices"]
    result = tools.write_scene(str(root), "porch", "A new porch.", labels=NEW_LABELS)
    assert result["ok"] is True
    assert result["kept"] == ["choices"]
    after = scenes_in(root)["porch"]["choices"]
    assert [c["label"] for c in after] == NEW_LABELS
    assert [{**c, "label": ""} for c in after] == [{**c, "label": ""} for c in before]
    assert scenes_in(root)["porch"]["text"] == "A new porch."


@pytest.mark.parametrize(
    ("scene", "args", "said"),
    [
        ("porch", {"labels": ["one"]}, "has 3 choice(s) but labels has 1"),
        (
            "porch",
            {"labels": NEW_LABELS, "choices": [{"label": "x", "goto": "home"}]},
            "pass choices or labels, not both",
        ),
        ("home", {"labels": ["x"]}, "has no choices written here to relabel"),
        ("attic", {"labels": ["x"]}, "has no choices written here to relabel"),
    ],
)
def test_labels_refuse_what_they_cannot_keep(
    tmp_path: Path, scene: str, args: dict[str, Any], said: str
) -> None:
    root = fresh(tmp_path)
    before = (root / "scenes" / "story.json").read_bytes()
    result = tools.write_scene(str(root), scene, "Text.", **args)
    assert result["ok"] is False
    assert said in result["error"]
    assert result["next_steps"]
    assert (root / "scenes" / "story.json").read_bytes() == before


def test_labels_refuse_a_choice_that_is_not_an_object(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    scenes = scenes_in(root)
    scenes["home"]["choices"] = ["not a choice"]
    (root / "scenes" / "story.json").write_text(json.dumps(scenes), "utf-8")
    result = tools.write_scene(str(root), "home", "Home.", labels=["x"])
    assert result["ok"] is False
    assert "scene 'home' choice 0" in result["problems"][0]["message"]


# --------------------------------------------------------------------------- #
# write_scenes: several scenes, checked together, written together
# --------------------------------------------------------------------------- #


def test_write_scenes_writes_linked_scenes_in_one_call(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    result = tools.write_scenes(
        str(root),
        [
            {
                "scene_id": "home",
                "text": "Home, with a garden gate.",
                "choices": [{"label": "Garden", "goto": "garden"}],
            },
            {
                "scene_id": "garden",
                "text": "A garden.",
                "choices": [{"label": "Shed", "goto": "garden_shed"}],
                "file": "outside",
            },
            {"scene_id": "garden_shed", "text": "A shed. The end."},
            {"scene_id": "porch", "text": "The porch again.", "labels": NEW_LABELS},
        ],
    )
    assert result["ok"] is True
    assert result["scenes"] == [
        {"scene_id": "home", "file": "scenes/story.json", "action": "replaced"},
        {"scene_id": "garden", "file": "scenes/outside.json", "action": "created"},
        # A new scene joins the file of one placed earlier in the same call.
        {"scene_id": "garden_shed", "file": "scenes/outside.json", "action": "created"},
        {
            "scene_id": "porch",
            "file": "scenes/story.json",
            "action": "replaced",
            "kept": ["choices"],
        },
    ]
    assert result["files"] == ["scenes/outside.json", "scenes/story.json"]
    # Nothing is left waiting: the links were written together.
    assert result["story"]["unwritten_scenes"] == []
    assert list(scenes_in(root, "outside")) == ["garden", "garden_shed"]


def test_write_scenes_writes_nothing_if_any_scene_is_malformed(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    before = (root / "scenes" / "story.json").read_bytes()
    result = tools.write_scenes(
        str(root),
        [
            {"scene_id": "home", "text": "Fine."},
            {"scene_id": "attic", "text": "Café", "file": "up"},
            {
                "scene_id": "loft",
                "text": "Hay.",
                "choices": [{"label": "x", "goto": "home", "if": {"vars": {"g": 1}}}],
            },
        ],
    )
    assert result["ok"] is False
    assert [p["scene"] for p in result["problems"]] == ["attic", "loft"]
    assert "get_reference(topic=" in result["problems"][1]["fix"]
    assert (root / "scenes" / "story.json").read_bytes() == before
    assert not (root / "scenes" / "up.json").exists()


def test_write_scenes_refuses_a_scene_twice_or_none(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    twice = tools.write_scenes(
        str(root),
        [{"scene_id": "home", "text": "A."}, {"scene_id": "home", "text": "B."}],
    )
    assert twice["ok"] is False
    assert "'home' appear more than once" in twice["error"]
    with pytest.raises(writing.ArgumentError, match="no scene to write"):
        writing.save_scenes(root, [])


def test_write_scenes_lists_only_its_own_problems_and_caps_them(
    tmp_path: Path,
) -> None:
    root = fresh(tmp_path)
    many = [
        {
            "scene_id": f"room{i}",
            "text": "R.",
            "choices": [
                {"label": "x", "goto": "home", "if": {"vars": {f"n{i}": {"gte": 1}}}},
                {"label": "y", "goto": "home"},
            ],
        }
        for i in range(30)
    ]
    many.append(
        {
            "scene_id": "porch",
            "text": "P.",
            "choices": [{"label": f"r{i}", "goto": f"room{i}"} for i in range(30)],
        }
    )
    result = tools.write_scenes(str(root), many)
    assert len(result["problems"]) == 25
    assert result["problems_not_shown"] == 5
    assert "5 more problem(s)" in result["next_steps"][1]


def test_write_scenes_puts_back_what_it_wrote_when_a_file_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = fresh(tmp_path)
    before = (root / "scenes" / "story.json").read_bytes()
    real = os.replace

    def full_disk(src: str, dst: str) -> None:
        if str(dst).endswith("c.json"):
            raise OSError("disk full")
        real(src, dst)

    monkeypatch.setattr(os, "replace", full_disk)
    result = tools.write_scenes(
        str(root),
        [
            {"scene_id": "home", "text": "Changed."},
            {"scene_id": "b1", "text": "B.", "file": "b"},
            {"scene_id": "c1", "text": "C.", "file": "c"},
        ],
    )
    assert result["ok"] is False
    assert "disk full" in result["error"]
    assert (root / "scenes" / "story.json").read_bytes() == before
    assert sorted(p.name for p in (root / "scenes").iterdir()) == ["story.json"]


def test_write_scenes_patches_base_scenes_in_a_pack(tmp_path: Path) -> None:
    base = fresh(tmp_path)
    pack = tmp_path / "pack"
    tools.new_story(str(pack), template="expansion", base=str(base))
    result = tools.write_scenes(
        str(pack),
        [
            {
                "scene_id": "home",
                "text": "",
                "choices": [{"label": "Garden", "goto": "garden"}],
            },
            {"scene_id": "garden", "text": "A garden. The end."},
        ],
        base=str(base),
    )
    assert result["ok"] is True
    assert result["scenes"][0]["action"] == "patched the base scene"
    assert result["scenes"][0]["appended_at"] == [0]
    assert result["scenes"][1]["action"] == "created"


def test_a_rewrite_says_which_fields_it_removed_and_their_old_values(
    tmp_path: Path,
) -> None:
    # Relabelling with labels must not lose the scene's art unsaid.
    root = fresh(tmp_path)
    tools.write_art(str(root), "moon", " ( )")
    tools.write_scene(str(root), "home", "Home.", art="moon")
    result = tools.write_scene(str(root), "home", "Home again.")
    assert result["dropped"] == {"art": "moon"}
    assert result["next_steps"][0].startswith(
        "This write removed fields the scene had, because it left them out: "
        "'home' (art)."
    )
    batch = tools.write_scenes(
        str(root), [{"scene_id": "porch", "text": "P.", "labels": NEW_LABELS}]
    )
    assert "dropped" not in batch["scenes"][0]
    assert not batch["next_steps"][0].startswith("This write removed")


def test_a_problem_elsewhere_with_no_scene_says_what_it_is(tmp_path: Path) -> None:
    root = fresh(tmp_path)
    choice = {"label": "x", "goto": "porch", "effect": {"flags": {"wet": True}}}
    tools.write_scene(str(root), "rain", "Rain.", choices=[choice])
    answer = tools.write_scene(str(root), "sun", "Sun.")
    assert any(
        entry.startswith("warning write-only-flag: ") and "'wet'" in entry
        for entry in answer["story"]["elsewhere"]
    )
