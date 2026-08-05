"""The MCP authoring tools, exercised as the plain functions they are.

No SDK and no transport here: ``nanorpg_mcp.tools`` is deliberately a module of
ordinary functions so the whole surface can be tested directly. Registration and
the stdio shell are ``test_mcp_server.py``'s job.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.bundle import write_bundle
from nanorpg.engine.loader import load_story
from nanorpg.engine.models import ValidationError
from nanorpg.engine.validator import validate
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
    """A two-scene story that validates and checks clean."""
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


# --------------------------------------------------------------------------- #
# validate_story
# --------------------------------------------------------------------------- #


def test_validate_story_accepts_a_sound_story(tmp_path: Path) -> None:
    result = tools.validate_story(linear(tmp_path))
    assert result == {"ok": True, "unreachable": []}


def test_validate_story_reports_unreachable_scenes_as_warnings(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"text": "B"},
                "orphan": {"text": "Nobody links here."},
            }
        },
    )
    result = tools.validate_story(str(story))
    # Non-fatal: the call succeeds and the warning rides alongside.
    assert result["ok"] is True
    assert any("orphan" in warning for warning in result["unreachable"])


def test_validate_story_passes_the_engine_message_through_verbatim(
    tmp_path: Path,
) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "nowhere"}]}
            }
        },
    )

    result = tools.validate_story(str(story))

    # The point of the tool is the engine's own author-facing wording; assert it
    # is reproduced exactly rather than merely "mentions the scene".
    with pytest.raises(ValidationError) as caught:
        validate(load_story(Path(str(story))))
    assert result == {"ok": False, "error": str(caught.value)}


def test_validate_story_reports_an_unloadable_path(tmp_path: Path) -> None:
    result = tools.validate_story(str(tmp_path / "absent"))
    assert result["ok"] is False
    assert "not a story directory" in result["error"]


def test_validate_story_accepts_a_bundle(tmp_path: Path) -> None:
    story = load_story(Path(linear(tmp_path / "base")))
    bundle_path = tmp_path / "packed.nanostory"
    write_bundle(story, bundle_path)

    assert tools.validate_story(str(bundle_path)) == {"ok": True, "unreachable": []}


def test_validate_story_layers_an_overlay(tmp_path: Path) -> None:
    base = write_story(
        tmp_path / "base",
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"text": "B"},
            }
        },
    )
    pack = write_story(
        tmp_path / "pack",
        # An empty "text" is the pure-patch idiom: graft a branch onto a base
        # scene without disturbing its prose.
        {
            "s.json": {
                "b": {"text": "", "choices": [{"label": "detour", "goto": "extra"}]},
                "extra": {"text": "New."},
            }
        },
        meta={"title": "Pack", "start": "b"},
    )

    # Without the overlay the base is sound; with it, the new scene is reachable.
    assert tools.validate_story(str(base), [str(pack)]) == {
        "ok": True,
        "unreachable": [],
    }


def test_validate_story_reports_a_dangling_link_into_a_missing_overlay(
    tmp_path: Path,
) -> None:
    base = write_story(
        tmp_path / "base",
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "packed"}]}
            }
        },
    )
    result = tools.validate_story(str(base))
    assert result["ok"] is False
    assert "packed" in result["error"]


# --------------------------------------------------------------------------- #
# lint_story
# --------------------------------------------------------------------------- #


def test_lint_story_reports_a_write_only_flag(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {
            "s.json": {
                "a": {
                    "text": "A",
                    "choices": [
                        {
                            "label": "on",
                            "goto": "b",
                            "effect": {"flags": {"noticed": True}},
                        }
                    ],
                },
                "b": {"text": "B"},
            }
        },
    )

    result = tools.lint_story(str(story))

    assert result["ok"] is True
    assert any("noticed" in f["message"] for f in result["findings"])
    assert {f["severity"] for f in result["findings"]} <= {"error", "warning"}


def test_lint_story_is_quiet_on_a_clean_story(tmp_path: Path) -> None:
    assert tools.lint_story(linear(tmp_path)) == {"ok": True, "findings": []}


def test_lint_story_reports_a_load_failure(tmp_path: Path) -> None:
    assert tools.lint_story(str(tmp_path / "absent"))["ok"] is False


# --------------------------------------------------------------------------- #
# check_story
# --------------------------------------------------------------------------- #


def test_check_story_reports_the_walk(tmp_path: Path) -> None:
    result = tools.check_story(linear(tmp_path))

    assert result["ok"] is True
    assert result["passes"] is True
    assert result["reachable_scenes"] == ["a", "b"]
    assert result["endings"] == ["b"]
    assert result["states_explored"] > 0
    assert result["truncated"] is False


def test_check_story_fails_a_story_with_no_reachable_ending(tmp_path: Path) -> None:
    story = write_story(
        tmp_path,
        {"s.json": {"a": {"text": "A", "choices": [{"label": "loop", "goto": "a"}]}}},
    )

    result = tools.check_story(str(story))

    assert result["passes"] is False
    assert any(f["severity"] == "error" for f in result["findings"])


def test_check_story_flags_a_truncated_walk(tmp_path: Path) -> None:
    result = tools.check_story(linear(tmp_path), max_states=1)
    assert result["truncated"] is True


def test_check_story_reports_a_load_failure(tmp_path: Path) -> None:
    assert tools.check_story(str(tmp_path / "absent"))["ok"] is False


# --------------------------------------------------------------------------- #
# graph_story
# --------------------------------------------------------------------------- #


def test_graph_story_renders_dot_by_default(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path))

    assert result["ok"] is True
    assert result["format"] == "dot"
    assert result["labels"] == "id"
    assert "digraph story {" in result["graph"]


def test_graph_story_renders_mermaid_with_text_labels(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path), fmt="mermaid", labels="text")

    assert result["format"] == "mermaid"
    assert "A hall." in result["graph"]


def test_graph_story_rejects_an_unknown_format(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path), fmt="svg")

    assert result["ok"] is False
    assert "svg" in result["error"]
    # The valid names come from the engine's registry, so they cannot drift.
    assert "mermaid" in result["error"]


def test_graph_story_rejects_an_unknown_label_mode(tmp_path: Path) -> None:
    result = tools.graph_story(linear(tmp_path), labels="verbose")

    assert result["ok"] is False
    assert "verbose" in result["error"]


def test_graph_story_reports_a_load_failure(tmp_path: Path) -> None:
    assert tools.graph_story(str(tmp_path / "absent"))["ok"] is False


# --------------------------------------------------------------------------- #
# export_story / validate_bundle
# --------------------------------------------------------------------------- #


def test_export_story_round_trips_through_validate_bundle(tmp_path: Path) -> None:
    exported = tools.export_story(linear(tmp_path))

    assert exported["ok"] is True
    assert exported["bundle"]["title"] == "Test"

    assert tools.validate_bundle(exported["bundle"]) == {"ok": True, "unreachable": []}


def test_export_story_reports_a_load_failure(tmp_path: Path) -> None:
    assert tools.export_story(str(tmp_path / "absent"))["ok"] is False


def test_validate_bundle_rejects_a_malformed_bundle() -> None:
    result = tools.validate_bundle({"title": "T"})

    assert result["ok"] is False
    assert result["error"]


def test_validate_bundle_needs_no_filesystem(tmp_path: Path) -> None:
    bundle = tools.export_story(linear(tmp_path))["bundle"]
    # Drafting in memory: break a link and the same checks still catch it.
    bundle["scenes"]["a"]["choices"][0]["goto"] = "nowhere"

    result = tools.validate_bundle(bundle)

    assert result["ok"] is False
    assert "nowhere" in result["error"]


# --------------------------------------------------------------------------- #
# merge_preview
# --------------------------------------------------------------------------- #


def test_merge_preview_separates_added_scenes_from_patched_ones(
    tmp_path: Path,
) -> None:
    base = write_story(
        tmp_path / "base",
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"text": "B"},
            }
        },
    )
    pack = write_story(
        tmp_path / "pack",
        # An empty "text" is the pure-patch idiom: graft a branch onto a base
        # scene without disturbing its prose.
        {
            "s.json": {
                "b": {"text": "", "choices": [{"label": "detour", "goto": "extra"}]},
                "extra": {"text": "New."},
            }
        },
        meta={"title": "Pack", "start": "b"},
    )

    result = tools.merge_preview(str(base), [str(pack)])

    # Both halves asserted: the added/patched split is a conditional expression,
    # which branch coverage cannot see, so each arm needs a real observation.
    assert result["added_scenes"] == ["extra"]
    assert result["patched_scenes"] == ["b"]
    assert result["unreachable"] == []


def test_merge_preview_keeps_base_choice_indices_stable(tmp_path: Path) -> None:
    base = write_story(
        tmp_path / "base",
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "first", "goto": "b"}]},
                "b": {"text": "B"},
            }
        },
    )
    pack = write_story(
        tmp_path / "pack",
        {"s.json": {"a": {"text": "", "choices": [{"label": "second", "goto": "b"}]}}},
        meta={"title": "Pack", "start": "a"},
    )

    merged = tools.merge_preview(str(base), [str(pack)])["bundle"]

    # Append-only: the base's choice stays at index 0 so saved `once` keys hold.
    labels = [choice["label"] for choice in merged["scenes"]["a"]["choices"]]
    assert labels == ["first", "second"]


def test_merge_preview_validates_the_merged_result(tmp_path: Path) -> None:
    base = write_story(
        tmp_path / "base",
        {
            "s.json": {
                "a": {"text": "A", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"text": "B"},
            }
        },
    )
    pack = write_story(
        tmp_path / "pack",
        {
            "s.json": {
                "b": {"text": "", "choices": [{"label": "detour", "goto": "missing"}]}
            }
        },
        meta={"title": "Pack", "start": "b"},
    )

    result = tools.merge_preview(str(base), [str(pack)])

    assert result["ok"] is False
    assert "missing" in result["error"]


def test_merge_preview_reports_an_unloadable_overlay(tmp_path: Path) -> None:
    result = tools.merge_preview(linear(tmp_path / "base"), [str(tmp_path / "absent")])
    assert result["ok"] is False


# --------------------------------------------------------------------------- #
# scaffold_story
# --------------------------------------------------------------------------- #


def test_scaffold_story_writes_a_story_that_already_checks_clean(
    tmp_path: Path,
) -> None:
    target = tmp_path / "fresh"

    result = tools.scaffold_story(str(target))

    assert result == {"ok": True, "path": str(target)}
    # The point of the scaffold is that it works, so prove it through the tools.
    assert tools.validate_story(str(target))["ok"] is True
    assert tools.check_story(str(target))["passes"] is True
    assert tools.lint_story(str(target)) == {"ok": True, "findings": []}


def test_scaffold_story_refuses_an_occupied_path(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.mkdir()
    (target / "notes.txt").write_text("mine", encoding="utf-8")

    result = tools.scaffold_story(str(target))

    assert result["ok"] is False
    # Refused up front: the author's file is untouched.
    assert (target / "notes.txt").read_text(encoding="utf-8") == "mine"


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #


def test_every_tool_is_listed_in_the_registry() -> None:
    exported = {
        getattr(tools, name)
        for name in tools.__all__
        if name != "TOOLS" and callable(getattr(tools, name))
    }
    assert set(tools.TOOLS) == exported


def test_every_tool_documents_itself_for_the_agent() -> None:
    # The SDK turns each docstring into the tool description the agent reads, so
    # a missing one is a user-facing hole, not a style lapse.
    for tool in tools.TOOLS:
        assert tool.__doc__
        assert tool.__doc__.isascii()
