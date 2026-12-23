"""The MCP authoring tools, exercised as the plain functions they are.

No SDK and no transport here: ``nanorpg_mcp.tools`` is deliberately a module of
ordinary functions so the whole surface can be tested directly. Registration and
the stdio shell are ``test_mcp_server.py``'s job; the shared answer shape is
``test_mcp_results.py``'s.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanorpg.engine.bundle import write_bundle
from nanorpg.engine.loader import load_story
from nanorpg_mcp import tools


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


def linear(root: Path) -> str:
    """A two-scene story that checks clean."""
    return str(
        write_story(
            root,
            {
                "s.json": {
                    "a": {"text": "A hall.", "choices": [{"label": "on", "goto": "b"}]},
                    "b": {"text": "The end."},
                }
            },
        )
    )


def codes(result: dict[str, Any]) -> list[str]:
    return [p["code"] for p in result["problems"]]


def base_and_pack(tmp_path: Path, pack_scenes: dict[str, Any]) -> tuple[str, str]:
    """A two-scene base and an expansion pack layered onto it."""
    base = linear(tmp_path / "base")
    pack = write_story(
        tmp_path / "pack", {"s.json": pack_scenes}, meta={"title": "P", "start": "b"}
    )
    return base, str(pack)


# --------------------------------------------------------------------------- #
# new_story
# --------------------------------------------------------------------------- #


def test_new_story_writes_a_starter_that_already_checks_clean(tmp_path: Path) -> None:
    target = tmp_path / "fresh"

    result = tools.new_story(str(target), title="My Tale")

    assert result["ok"] is True
    assert result["path"] == str(target.resolve())
    assert result["next_steps"]
    meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
    assert meta["title"] == "My Tale"
    full = tools.check_story(str(target), depth="full")
    assert full["verdict"] == "clean", full["problems"]


def test_new_story_without_a_title_keeps_the_starter_title(tmp_path: Path) -> None:
    target = tmp_path / "fresh"
    assert tools.new_story(str(target))["ok"] is True
    meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
    assert meta["title"] == "The Lantern"


def test_new_story_refuses_an_occupied_path_as_a_path_problem(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.mkdir()
    (target / "notes.txt").write_text("mine", encoding="utf-8")

    result = tools.new_story(str(target))

    assert result["ok"] is False
    assert "non-empty directory" in result["error"]
    assert "new_story" in result["next_steps"][0]
    assert (target / "notes.txt").read_text(encoding="utf-8") == "mine"


def test_new_story_refuses_a_non_ascii_title_before_writing(tmp_path: Path) -> None:
    target = tmp_path / "fresh"
    result = tools.new_story(str(target), title="Café")
    assert result["ok"] is False
    assert codes(result) == ["invalid-content"]
    assert not target.exists()


# --------------------------------------------------------------------------- #
# check_story
# --------------------------------------------------------------------------- #


def test_quick_check_of_a_clean_story(tmp_path: Path) -> None:
    result = tools.check_story(linear(tmp_path))
    assert result["ok"] is True
    assert result["verdict"] == "clean"
    assert result["problems"] == []
    assert "depth='full'" in result["next_steps"][0]
    assert "endings" not in result  # the walk is full depth only


def test_full_check_reports_the_walk(tmp_path: Path) -> None:
    result = tools.check_story(linear(tmp_path), depth="full")
    assert result["verdict"] == "clean"
    assert result["endings"] == ["b"]
    assert result["reachable_scenes"] == 2
    assert result["states_explored"] > 0
    assert result["truncated"] is False
    assert "play_path" in result["next_steps"][0]


def test_check_lists_every_parse_problem_at_once_with_fixes(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "x", "goto": "a", "if": 3}]},
                "b": {"txt": "B"},
            }
        },
    )
    result = tools.check_story(str(story))
    assert result["ok"] is True  # checking worked; the story is what is wrong
    assert result["verdict"] == "errors"
    assert [(p["scene"], p.get("choice")) for p in result["problems"]] == [
        ("a", 0),
        ("b", None),
    ]
    # The fix points at the reference section for the field that is wrong.
    assert "topic='conditions'" in result["problems"][0]["fix"]
    assert "does not parse" in result["next_steps"][0]


def test_check_names_the_scene_to_write_for_a_dangling_goto(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "choices": [{"label": "on", "goto": "next"}]}}},
    )
    result = tools.check_story(str(story), depth="full")
    (dangling,) = result["problems"]
    assert dangling["code"] == "dangling-goto"
    assert (dangling["scene"], dangling["choice"]) == ("a", 0)
    assert "Write scene 'next'" in dangling["fix"]
    assert result["verdict"] == "errors"
    assert "endings" not in result  # no walk over a broken graph


def test_check_reports_orphans_and_lint_as_warnings(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {
                    "text": "A",
                    "choices": [
                        {"label": "on", "goto": "b", "effect": {"flags": {"x": True}}}
                    ],
                },
                "b": {"text": "B"},
                "orphan": {"text": "O"},
            }
        },
    )
    result = tools.check_story(str(story))
    assert result["verdict"] == "warnings"
    assert codes(result) == ["unreachable-scene", "write-only-flag"]
    assert "start scene 'a'" in result["problems"][0]["fix"]
    assert result["next_steps"][0].startswith("Review the warnings")


def test_full_check_finds_what_only_the_walk_can(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "choices": [{"label": "loop", "goto": "a"}]}}},
    )
    result = tools.check_story(str(story), depth="full")
    assert codes(result) == ["no-ending"]
    assert result["verdict"] == "errors"


def test_full_check_flags_a_truncated_walk(tmp_path: Path) -> None:
    result = tools.check_story(linear(tmp_path), depth="full", max_states=1)
    assert result["truncated"] is True
    assert "truncation" in codes(result)


def test_check_reports_an_unknown_addon_as_a_problem(tmp_path: Path) -> None:
    story = write_story(
        tmp_path / "s",
        {"s.json": {"a": {"text": "A"}}},
        meta={"title": "T", "start": "a", "addons": ["fly"]},
    )
    result = tools.check_story(str(story))
    assert result["verdict"] == "errors"
    assert "unknown addon 'fly'" in result["problems"][0]["message"]


def test_check_accepts_a_bundle(tmp_path: Path) -> None:
    bundle_path = tmp_path / "packed.nanostory"
    write_bundle(load_story(Path(linear(tmp_path / "base"))), bundle_path)
    assert tools.check_story(str(bundle_path))["verdict"] == "clean"


def test_check_layers_overlays_before_checking(tmp_path: Path) -> None:
    base, pack = base_and_pack(
        tmp_path,
        {
            "b": {"text": "", "choices": [{"label": "detour", "goto": "extra"}]},
            "extra": {"text": "New."},
        },
    )
    assert tools.check_story(base, overlays=[pack])["verdict"] == "clean"


def test_a_missing_path_says_where_it_looked(tmp_path: Path) -> None:
    result = tools.check_story(str(tmp_path / "absent"))
    assert result["ok"] is False
    assert str((tmp_path / "absent").resolve()) in result["error"]
    assert "working directory" in result["error"]


# --------------------------------------------------------------------------- #
# graph_story / export_story
# --------------------------------------------------------------------------- #


def test_graph_story_renders_mermaid_by_default(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path))
    assert result["ok"] is True
    assert result["format"] == "mermaid"
    assert "flowchart" in result["graph"]


def test_graph_story_renders_dot_with_text_labels(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path), fmt="dot", labels="text")
    assert "digraph story {" in result["graph"]
    assert "A hall." in result["graph"]


def test_graph_story_refuses_a_broken_graph_with_fixes(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "choices": [{"label": "on", "goto": "z"}]}}},
    )
    result = tools.graph_story(str(story))
    assert result["ok"] is False
    assert codes(result) == ["dangling-goto"]
    assert "Write scene 'z'" in result["problems"][0]["fix"]


def test_export_story_returns_the_bundle(tmp_path: Path) -> None:
    result = tools.export_story(linear(tmp_path))
    assert result["ok"] is True
    assert result["bundle"]["title"] == "Test"
    assert set(result["bundle"]["scenes"]) == {"a", "b"}


def _two_parts(root: Path) -> str:
    """A hall part (h_*) with art, and a cellar part (c_*) past it."""
    return str(
        write_story(
            root,
            {
                "hall.json": {
                    "h_door": {
                        "text": "A door.",
                        "art": "door",
                        "choices": [{"label": "in", "goto": "h_room"}],
                    },
                    "h_room": {
                        "text": "A room.",
                        "choices": [{"label": "down", "goto": "c_stairs"}],
                    },
                },
                "cellar.json": {
                    "c_stairs": {
                        "text": "Stairs.",
                        "art": "stairs",
                        "choices": [{"label": "on", "goto": "c_end"}],
                    },
                    "c_end": {"text": "The end."},
                },
            },
            meta={"title": "Test", "start": "h_door"},
            art={"door": "[]", "stairs": "//"},
        )
    )


def test_graph_and_export_take_a_part(tmp_path: Path) -> None:
    path = _two_parts(tmp_path)
    graph = tools.graph_story(path, fmt="dot", prefix="h_")
    assert graph["part"] == {"prefix": "h_", "scenes": 2}
    assert '"c_stairs" [label="c_stairs", style=dotted];' in graph["graph"]
    assert '"c_stairs" -> "c_end"' not in graph["graph"]
    bundle = tools.export_story(path, files=["cellar"])
    assert set(bundle["bundle"]["scenes"]) == {"c_stairs", "c_end"}
    assert bundle["bundle"]["art"] == {"stairs": "//"}
    assert bundle["links_out"] == []
    hall = tools.export_story(path, prefix="h_")
    assert hall["links_out"] == ["c_stairs"]
    whole = tools.export_story(path)
    assert "part" not in whole and "links_out" not in whole


def test_a_part_that_matches_nothing_is_refused(tmp_path: Path) -> None:
    result = tools.graph_story(_two_parts(tmp_path), prefix="zz_")
    assert result["ok"] is False
    assert "no scene matches" in result["error"]


def test_a_part_names_the_files_of_the_story_it_was_given(tmp_path: Path) -> None:
    # An expansion's scene files are its own: 's' is the base's s.json.
    base, pack = base_and_pack(tmp_path, {"extra": {"text": "New."}})
    result = tools.graph_story(base, overlays=[pack], files=["s"])
    assert result["part"]["scenes"] == 2


# --------------------------------------------------------------------------- #
# preview_expansion
# --------------------------------------------------------------------------- #


def test_preview_separates_added_scenes_from_patched_ones(tmp_path: Path) -> None:
    base, pack = base_and_pack(
        tmp_path,
        {
            "b": {"text": "", "choices": [{"label": "detour", "goto": "extra"}]},
            "extra": {"text": "New."},
        },
    )
    result = tools.preview_expansion(base, [pack])
    # Both arms of the added/patched split need a real observation.
    assert result["added_scenes"] == ["extra"]
    assert result["patched_scenes"] == ["b"]
    assert result["verdict"] == "clean"


def test_preview_checks_the_merged_result(tmp_path: Path) -> None:
    base, pack = base_and_pack(
        tmp_path,
        {"b": {"text": "", "choices": [{"label": "detour", "goto": "missing"}]}},
    )
    result = tools.preview_expansion(base, [pack])
    assert result["ok"] is True
    assert result["verdict"] == "errors"
    assert "Write scene 'missing'" in result["problems"][0]["fix"]


def test_preview_reports_an_unloadable_overlay(tmp_path: Path) -> None:
    result = tools.preview_expansion(linear(tmp_path / "b"), [str(tmp_path / "no")])
    assert result["ok"] is False


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #


def test_every_exported_tool_is_registered() -> None:
    exported = {
        getattr(tools, name)
        for name in tools.__all__
        if name not in {"TOOLS", "ToolSpec"}
    }
    assert {spec.fn for spec in tools.TOOLS} == exported


def test_every_tool_documents_itself_for_the_agent() -> None:
    # The SDK turns each docstring into the tool description the agent reads.
    for spec in tools.TOOLS:
        assert spec.fn.__doc__
        assert spec.fn.__doc__.isascii()
        assert spec.title


def test_only_writing_tools_claim_to_write() -> None:
    writers = {spec.fn.__name__ for spec in tools.TOOLS if not spec.read_only}
    assert writers == {
        "new_story",
        "write_scene",
        "write_scenes",
        "delete_scene",
        "write_art",
        "set_story_info",
        "save_witness",
        "repair_witnesses",
        "generate_witnesses",
    }


# --------------------------------------------------------------------------- #
# get_reference
# --------------------------------------------------------------------------- #


def test_get_reference_defaults_to_the_overview() -> None:
    result = tools.get_reference()
    assert result["ok"] is True
    assert result["topic"] == "overview"
    assert "- conditions: " in result["text"]


def test_get_reference_serves_one_section() -> None:
    text = tools.get_reference("conditions")["text"]
    assert text.startswith("## Conditions (`if`)")
    assert "`eq`, `ne`, `lt`, `lte`, `gt`, `gte`" in text
    assert "### Effects" not in text


def test_preview_says_when_a_patch_replaces_text_or_art(tmp_path: Path) -> None:
    base, pack = base_and_pack(
        tmp_path,
        {"b": {"text": "New words.", "art": "pic", "choices": []}},
    )
    (Path(pack) / "art" / "pic.txt").write_text("*", encoding="utf-8")
    result = tools.preview_expansion(base, [pack])
    assert result["patched_scenes"] == ["b"]
    assert result["patches"] == ["b: replaces the text", "b: replaces the art"]


def test_get_reference_maps_command_line_flags_to_tools() -> None:
    endings = tools.get_reference("endings")
    assert "--check" in endings["text"]
    assert "check_story depth='full'" in endings["note"]
    assert "note" not in tools.get_reference("conditions")


def test_the_lint_runs_while_links_are_still_broken(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {
                    "text": "A",
                    "choices": [
                        {"label": "x", "goto": "later", "if": {"all": ["has_oil"]}},
                    ],
                }
            }
        },
    )
    assert codes(tools.check_story(str(story))) == [
        "dangling-goto",
        "read-never-set-flag",
    ]


def test_the_overview_names_the_file_of_a_pack_scene(tmp_path: Path) -> None:
    base, pack = base_and_pack(tmp_path, {"extra": {"text": "New."}})
    scenes = tools.story_overview(base, overlays=[pack])["scenes"]
    files = {scene["id"]: scene["file"] for scene in scenes}
    assert files["a"] == "scenes/s.json"
    assert files["extra"] == str(Path(pack) / "scenes" / "s.json")


def test_any_command_line_flag_earns_the_note() -> None:
    assert "note" in tools.get_reference("expansions")


def test_a_loading_tool_refuses_an_unknown_addon_with_its_problem(
    tmp_path: Path,
) -> None:
    story = write_story(
        tmp_path / "s",
        {"s.json": {"a": {"text": "A"}}},
        meta={"title": "T", "start": "a", "addons": ["fly"]},
    )
    result = tools.play_path(str(story))
    assert result["ok"] is False
    assert "unknown addon 'fly'" in result["problems"][0]["message"]
