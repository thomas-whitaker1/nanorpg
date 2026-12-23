"""Loader tests: merging scene files, parsing fields, and failure messages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.bundle import BUNDLE_SOURCE, write_bundle
from nanorpg.engine.loader import (
    DIRECTORY_SOURCE,
    bundled_demo_path,
    bundled_stories_path,
    discover_stories,
    load_any,
    load_story,
    merge_stories,
    story_title,
)
from nanorpg.engine.models import ContentError


def write_story(
    root: Path,
    scene_files: dict[str, dict[str, Any]],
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


_SOURCES = (BUNDLE_SOURCE, DIRECTORY_SOURCE)

#: Nesting deep enough that json.loads gives up with a RecursionError.
_NESTING_DEPTH = 20_000


def test_load_any_loads_a_directory(tmp_path: Path) -> None:
    story_dir = write_story(tmp_path, {"s.json": {"a": {"text": "Hi."}}})
    assert load_any(story_dir, sources=_SOURCES).title == "Test"


def test_load_any_loads_a_bundle(tmp_path: Path) -> None:
    src = write_story(tmp_path / "src", {"s.json": {"a": {"text": "Hi."}}})
    story = load_story(src)
    bundle = tmp_path / "tale.nanostory"
    write_bundle(story, bundle)
    assert load_any(bundle, sources=_SOURCES) == story


def test_load_any_rejects_an_unrecognized_path(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="not a story directory or a recognized"):
        load_any(tmp_path / "mystery.xyz", sources=_SOURCES)


def test_load_any_defaults_to_directory_only(tmp_path: Path) -> None:
    story_dir = write_story(tmp_path, {"s.json": {"a": {"text": "Hi."}}})
    assert load_any(story_dir).title == "Test"


def test_load_story_reports_a_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="story directory not found"):
        load_story(tmp_path / "nope")


def test_merges_multiple_scene_files(tmp_path: Path) -> None:
    story = load_story(
        write_story(
            tmp_path,
            {
                "zone1.json": {
                    "a": {"text": "A", "choices": [{"label": "go", "goto": "b"}]}
                },
                "zone2.json": {"b": {"text": "B"}, "c": {"text": "C"}},
            },
            meta={"title": "Two Zones", "start": "a"},
        )
    )

    assert story.title == "Two Zones"
    assert story.start == "a"
    assert set(story.scenes) == {"a", "b", "c"}
    assert story.scenes["a"].choices[0].goto == "b"


def test_parses_choice_effect_condition_and_once(tmp_path: Path) -> None:
    story = load_story(
        write_story(
            tmp_path,
            {
                "s.json": {
                    "a": {
                        "text": "A",
                        "choices": [
                            {
                                "label": "take lantern",
                                "goto": "a",
                                "once": True,
                                "effect": {"items": {"add": ["lantern"]}},
                            },
                            {
                                "label": "cellar",
                                "goto": "a",
                                "if": {
                                    "items": ["lantern"],
                                    "vars": {"gold": {"gte": 10}},
                                },
                            },
                        ],
                    }
                }
            },
        )
    )

    take, gated = story.scenes["a"].choices
    assert take.once is True
    assert take.effect is not None and take.effect.add_items == ("lantern",)
    assert gated.condition is not None
    assert gated.condition.items == ("lantern",)
    (check,) = gated.condition.var_checks
    assert (check.name, check.op, check.value) == ("gold", "gte", 10)


def test_loads_art_by_stem(tmp_path: Path) -> None:
    story = load_story(
        write_story(
            tmp_path,
            {"s.json": {"a": {"text": "A", "art": "cottage"}}},
            art={"cottage": "  /\\  \n /  \\ \n"},
        )
    )
    assert story.scenes["a"].art == "cottage"
    # Trailing newline is stripped, interior art is preserved verbatim.
    assert story.art["cottage"] == "  /\\  \n /  \\ "


def test_duplicate_scene_id_across_files_raises(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {
            "one.json": {"a": {"text": "A"}},
            "two.json": {"a": {"text": "duplicate"}},
        },
    )
    with pytest.raises(ContentError, match=r"duplicate scene id 'a'"):
        load_story(root)


def test_duplicate_scene_id_within_one_file_raises(tmp_path: Path) -> None:
    # Written as raw text: a Python dict cannot express a repeated key, and
    # json.loads would keep only the last one without the parser's hook.
    write_story(tmp_path, {"one.json": {}})
    (tmp_path / "scenes" / "one.json").write_text(
        '{"a": {"text": "A"}, "a": {"text": "duplicate"}}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"one\.json: duplicate key 'a'"):
        load_story(tmp_path)


def test_duplicate_field_within_one_scene_raises(tmp_path: Path) -> None:
    write_story(tmp_path, {"one.json": {}})
    (tmp_path / "scenes" / "one.json").write_text(
        '{"a": {"text": "A", "text": "B"}}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"one\.json: duplicate key 'text'"):
        load_story(tmp_path)


def test_duplicate_key_in_meta_raises(tmp_path: Path) -> None:
    write_story(tmp_path, {"one.json": {"a": {"text": "A"}}})
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a", "start": "b"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"meta\.json: duplicate key 'start'"):
        load_story(tmp_path)


def test_missing_meta_raises(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        '{"a": {"text": "A"}}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"meta\.json not found"):
        load_story(tmp_path)


def test_an_unreadable_meta_is_a_content_error_not_a_traceback(
    tmp_path: Path,
) -> None:
    # Reading a directory raises PermissionError on Windows and
    # IsADirectoryError on POSIX; either is a broken story, not a crash.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        '{"a": {"text": "A"}}', encoding="utf-8"
    )
    (tmp_path / "meta.json").mkdir()
    with pytest.raises(ContentError, match=r"could not read meta\.json in "):
        load_story(tmp_path)


def test_directories_named_like_content_files_are_skipped(tmp_path: Path) -> None:
    root = write_story(tmp_path, {"s.json": {"a": {"text": "A"}}})
    (root / "scenes" / "folder.json").mkdir()
    (root / "art" / "folder.txt").mkdir()
    story = load_story(root)
    assert list(story.scenes) == ["a"]
    assert story.art == {}


def test_invalid_json_names_the_file(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "broken.json").write_text("{ not json", encoding="utf-8")
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"broken\.json: invalid JSON"):
        load_story(tmp_path)


def test_deeply_nested_json_is_a_content_error(tmp_path: Path) -> None:
    # json.loads raises RecursionError, not JSONDecodeError, past a certain depth.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "deep.json").write_text(
        "[" * _NESTING_DEPTH + "]" * _NESTING_DEPTH, encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"deep\.json: invalid JSON"):
        load_story(tmp_path)


def test_a_non_utf8_scene_file_is_a_content_error(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "raw.json").write_bytes(b'{"a": {"text": "\xff\xfe"}}')
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"raw\.json is not valid UTF-8 text"):
        load_story(tmp_path)


def test_a_non_utf8_art_file_is_a_content_error(tmp_path: Path) -> None:
    root = write_story(tmp_path, {"s.json": {"a": {"text": "A", "art": "sigil"}}})
    (root / "art" / "sigil.txt").write_bytes(b"\xff\xfe not utf-8")
    with pytest.raises(ContentError, match=r"sigil\.txt is not valid UTF-8 text"):
        load_story(root)


def test_art_carrying_an_escape_sequence_is_refused(tmp_path: Path) -> None:
    # Art is written to the terminal verbatim at column 0, so a story shared as
    # a directory must not be able to smuggle a screen-wipe through it.
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "art": "sigil"}}},
        art={"sigil": "  /\\  \n\033[2J\n"},
    )
    with pytest.raises(
        ContentError,
        match=r"art file sigil\.txt contains a control character \(0x1b\)",
    ):
        load_story(root)


def test_art_may_still_use_tabs_and_blank_lines(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "art": "sigil"}}},
        art={"sigil": "\tone\n\n\ttwo\n"},
    )
    assert load_story(root).art["sigil"] == "\tone\n\n\ttwo"


def test_a_story_title_carrying_an_escape_sequence_is_refused(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={"title": "Doom\033[2J", "start": "a"},
    )
    with pytest.raises(
        ContentError, match=r"meta\.json 'title' contains a control character"
    ):
        load_story(root)


def test_meta_must_be_an_object(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        '{"a": {"text": "A"}}', encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ContentError, match=r"meta\.json must be an object"):
        load_story(tmp_path)


def test_meta_title_must_be_a_string(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        '{"a": {"text": "A"}}', encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text('{"title": 7, "start": "a"}', encoding="utf-8")
    with pytest.raises(ContentError, match=r"meta\.json 'title' must be a string"):
        load_story(tmp_path)


def test_meta_start_must_be_a_string(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        '{"a": {"text": "A"}}', encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text('{"title": "T"}', encoding="utf-8")
    with pytest.raises(ContentError, match=r"meta\.json 'start' must be a string"):
        load_story(tmp_path)


def test_missing_scenes_directory_raises(tmp_path: Path) -> None:
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"scenes directory not found"):
        load_story(tmp_path)


def test_every_content_problem_is_reported_at_once(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {
            "a.json": {
                "a": {"text": "A", "choices": [{"label": "x"}, {"goto": "a"}]},
                "b": {"txt": "B"},
            },
            "c.json": {"a": {"text": "again"}},
        },
    )
    (root / "scenes" / "d.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(ContentError) as excinfo:
        load_story(root)
    err = excinfo.value
    assert str(err).startswith("story content has 5 problems:\n  - ")
    located = [(p.code, p.scene, p.choice) for p in err.problems]
    assert located == [
        ("invalid-content", "a", 0),  # both bad choices of one scene ...
        ("invalid-content", "a", 1),
        ("invalid-content", "b", None),  # ... the next scene ...
        ("duplicate-scene", "a", None),  # ... the next file ...
        ("invalid-content", None, None),  # ... and a file that is not JSON.
    ]
    assert "scene 'a' choice 1: choice is missing required field 'label'" in str(err)
    assert "d.json: invalid JSON" in str(err)


def test_a_lone_content_problem_keeps_its_own_message(tmp_path: Path) -> None:
    root = write_story(tmp_path, {"s.json": {"a": {"text": 5}}})
    with pytest.raises(ContentError) as excinfo:
        load_story(root)
    assert str(excinfo.value) == "scene 'a' 'text' must be a string (got 5)"
    assert excinfo.value.problems[0].scene == "a"


def test_no_scene_files_raises(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"no scene files"):
        load_story(tmp_path)


def test_scene_file_must_be_an_object(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "meta.json").write_text(
        '{"title": "T", "start": "a"}', encoding="utf-8"
    )
    with pytest.raises(ContentError, match=r"map of scene id -> scene\) must be an"):
        load_story(tmp_path)


def test_unknown_choice_field_is_reported_with_context(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "x", "goto": "a", "iff": {}}]}
            }
        },
    )
    with pytest.raises(ContentError, match=r"scene 'a' choice 0:.*unknown field"):
        load_story(root)


def test_meta_rejects_unknown_fields(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={"title": "T", "start": "a", "addonz": []},  # typo
    )
    with pytest.raises(
        ContentError, match=r"meta\.json has unknown field\(s\): 'addonz'"
    ):
        load_story(root)


def test_meta_parses_declared_addons(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={
            "title": "T",
            "start": "a",
            "addons": ["undo", {"name": "status", "vars": ["hp"], "items": True}],
        },
    )
    story = load_story(root)
    assert [spec.name for spec in story.addons] == ["undo", "status"]
    assert story.addons[0].options == {}
    assert story.addons[1].options == {"vars": ["hp"], "items": True}


def test_meta_addons_must_be_a_list(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={"title": "T", "start": "a", "addons": "undo"},
    )
    with pytest.raises(ContentError, match=r"meta\.json 'addons' must be a list"):
        load_story(root)


# -- merge_stories (modular expansions) --------------------------------------


def test_merge_adds_new_scenes(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {"s.json": {"a": {"text": "A", "choices": [{"label": "go", "goto": "b"}]}}},
        )
    )
    overlay = load_story(
        write_story(tmp_path / "ext", {"s.json": {"b": {"text": "B (added)"}}})
    )

    merged = merge_stories(base, overlay)

    assert set(merged.scenes) == {"a", "b"}
    assert merged.scenes["b"].text == "B (added)"
    # The base owns title and start.
    assert (merged.title, merged.start) == (base.title, base.start)


def test_merge_appends_choices_to_an_existing_scene(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {
                "s.json": {
                    "a": {
                        "text": "Tavern.",
                        "choices": [{"label": "Leave", "goto": "a"}],
                    }
                }
            },
        )
    )
    # A pure patch: empty text keeps the base prose, the new choice is appended
    # and the destination scene supplied.
    overlay = load_story(
        write_story(
            tmp_path / "ext",
            {
                "s.json": {
                    "a": {
                        "text": "",
                        "choices": [{"label": "Cellar", "goto": "cellar"}],
                    },
                    "cellar": {"text": "A dark cellar."},
                }
            },
        )
    )

    merged = merge_stories(base, overlay)
    scene = merged.scenes["a"]

    # Base text untouched; base choice keeps index 0, the overlay's lands at 1.
    assert scene.text == "Tavern."
    assert [c.label for c in scene.choices] == ["Leave", "Cellar"]
    assert scene.choices[1].goto == "cellar"


def test_merge_overlay_text_replaces_only_when_nonempty(tmp_path: Path) -> None:
    base = load_story(
        write_story(tmp_path / "base", {"s.json": {"a": {"text": "old"}}})
    )
    replace = load_story(
        write_story(tmp_path / "r", {"s.json": {"a": {"text": "new"}}})
    )
    assert merge_stories(base, replace).scenes["a"].text == "new"


def test_merge_overlay_art_replaces_only_when_set(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {"s.json": {"a": {"text": "A", "art": "base_art"}}},
            art={"base_art": "<base>"},
        )
    )
    # Overlay patches scene 'a' without art -> the base scene keeps its art id.
    keep = load_story(write_story(tmp_path / "keep", {"s.json": {"a": {"text": ""}}}))
    assert merge_stories(base, keep).scenes["a"].art == "base_art"

    # Overlay that sets a new art id replaces it (and supplies the file).
    swap = load_story(
        write_story(
            tmp_path / "swap",
            {"s.json": {"a": {"text": "", "art": "swap_art"}}},
            art={"swap_art": "<swap>"},
        )
    )
    merged = merge_stories(base, swap)
    assert merged.scenes["a"].art == "swap_art"
    assert merged.art == {"base_art": "<base>", "swap_art": "<swap>"}


def test_merge_rejects_duplicate_art_id(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {"s.json": {"a": {"text": "A"}}},
            art={"shared": "<base>"},
        )
    )
    overlay = load_story(
        write_story(
            tmp_path / "ext",
            {"s.json": {"b": {"text": "B"}}},
            art={"shared": "<ext>"},
        )
    )
    with pytest.raises(ContentError, match=r"expansion redefines art 'shared'"):
        merge_stories(base, overlay)


def test_merge_unions_addons_dedup_by_name_base_first(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {"s.json": {"a": {"text": "A"}}},
            meta={"title": "T", "start": "a", "addons": ["undo"]},
        )
    )
    overlay = load_story(
        write_story(
            tmp_path / "ext",
            {"s.json": {"b": {"text": "B"}}},
            # 'undo' is already declared by the base (dropped); 'locked' is new.
            meta={"title": "Ext", "start": "b", "addons": ["undo", "locked"]},
        )
    )
    merged = merge_stories(base, overlay)
    assert [spec.name for spec in merged.addons] == ["undo", "locked"]


def test_merge_folds_multiple_overlays_in_order(tmp_path: Path) -> None:
    base = load_story(
        write_story(
            tmp_path / "base",
            {"s.json": {"a": {"text": "A", "choices": []}}},
        )
    )
    one = load_story(
        write_story(
            tmp_path / "one",
            {"s.json": {"a": {"text": "", "choices": [{"label": "1", "goto": "a"}]}}},
        )
    )
    two = load_story(
        write_story(
            tmp_path / "two",
            {"s.json": {"a": {"text": "", "choices": [{"label": "2", "goto": "a"}]}}},
        )
    )
    merged = merge_stories(base, one, two)
    assert [c.label for c in merged.scenes["a"].choices] == ["1", "2"]


# -- discovery / launcher helpers --------------------------------------------


def test_bundled_demo_lives_under_bundled_stories() -> None:
    demo = bundled_demo_path()
    assert demo.name == "demo"
    assert demo.parent == bundled_stories_path()
    assert (demo / "meta.json").is_file()


def test_discover_stories_finds_only_story_dirs(tmp_path: Path) -> None:
    write_story(tmp_path / "alpha", {"s.json": {"a": {"text": "A"}}})
    write_story(tmp_path / "beta", {"s.json": {"a": {"text": "A"}}})
    (tmp_path / "not_a_story").mkdir()  # no meta.json -> skipped
    (tmp_path / "loose.txt").write_text("x", encoding="utf-8")  # file -> skipped

    found = discover_stories(tmp_path)

    assert [path.name for path in found] == ["alpha", "beta"]


def test_discover_stories_missing_root_is_empty(tmp_path: Path) -> None:
    assert discover_stories(tmp_path / "nope") == []


def test_discover_stories_defaults_to_bundled_content() -> None:
    names = {path.name for path in discover_stories()}
    assert {"demo", "olympiad"} <= names


def test_story_title_reads_meta(tmp_path: Path) -> None:
    root = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A"}}},
        meta={
            "title": "Named",
            "start": "a",
        },
    )
    assert story_title(root) == "Named"


def test_story_title_falls_back_to_dir_name_when_meta_broken(tmp_path: Path) -> None:
    story = tmp_path / "fallback"
    story.mkdir()
    (story / "meta.json").write_text("{ not json", encoding="utf-8")
    assert story_title(story) == "fallback"
