"""Conditional paragraphs: scene prose shown only while a condition holds.

Covers the whole surface: parsing, composition and the play loop, expansion
merging, export, the lint (and the walk ignoring them), and the MCP tools.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import lint_story, walk_states
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.game import Game
from nanorpg.engine.loader import merge_stories
from nanorpg.engine.models import (
    AddonSpec,
    Choice,
    Condition,
    ContentError,
    Effect,
    InitialState,
    Paragraph,
    Scene,
    Story,
    VarCheck,
)
from nanorpg.engine.prose import presented, scene_text
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import GameState
from nanorpg_mcp import reading, results, tools

_MET = Condition(all_flags=("met",))
_NOT_MET = Condition(none_flags=("met",))


def _smithy(text: str = "The smith looks up.") -> Scene:
    return Scene(
        "smithy",
        text,
        (Choice("Leave", "end"),),
        paragraphs=(
            Paragraph(_MET, "He nods: you are known here."),
            Paragraph(_NOT_MET, "He goes back to his work."),
            Paragraph(Condition(items=("ring",)), "His eyes go to your ring."),
        ),
    )


def _story(scenes: dict[str, Scene], **kw: Any) -> Story:
    return Story("T", "a", scenes, {}, **kw)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_paragraphs_parse_in_order() -> None:
    scene = Scene.from_dict(
        "s",
        {
            "text": "T",
            "paragraphs": [
                {"if": {"all": ["met"]}, "text": "One."},
                {"if": {"vars": {"gold": {"gte": 2}}}, "text": "Two."},
            ],
        },
    )
    assert scene.paragraphs == (
        Paragraph(_MET, "One."),
        Paragraph(Condition(var_checks=(VarCheck("gold", "gte", 2),)), "Two."),
    )


@pytest.mark.parametrize(
    ("paragraph", "message"),
    [
        ({"text": "x"}, "missing required field 'if'"),
        ({"if": {}}, "missing required field 'text'"),
        ({"if": {}, "text": "x", "when": {}}, "unknown field"),
        ({"if": {}, "text": "café"}, "non-ASCII"),
        ("text", "paragraph must be an object"),
    ],
)
def test_a_bad_paragraph_is_located_in_its_scene(paragraph: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message) as caught:
        Scene.from_dict("s", {"text": "T", "paragraphs": [paragraph]})
    assert str(caught.value).startswith("scene 's' paragraph 0: ")
    assert caught.value.problems[0].scene == "s"


def test_paragraphs_must_be_a_list_and_are_reported_with_other_problems() -> None:
    with pytest.raises(ContentError) as caught:
        Scene.from_dict("s", {"paragraphs": {}})
    messages = [p.message for p in caught.value.problems]
    assert "scene 's' is missing required field 'text'" in messages
    assert "scene 's' 'paragraphs' must be a list (got an object)" in messages


# --------------------------------------------------------------------------- #
# What the player reads
# --------------------------------------------------------------------------- #


def test_scene_text_appends_each_paragraph_that_holds() -> None:
    scene = _smithy()
    assert scene_text(scene, GameState()) == (
        "The smith looks up.\n\nHe goes back to his work."
    )
    met = GameState(flags={"met"}, inventory=["ring"])
    assert scene_text(scene, met) == (
        "The smith looks up.\n\nHe nods: you are known here.\n\n"
        "His eyes go to your ring."
    )


def test_an_empty_text_adds_no_blank_line_before_a_paragraph() -> None:
    assert scene_text(_smithy(""), GameState()) == "He goes back to his work."


def test_presented_resolves_the_paragraphs_into_the_text() -> None:
    shown = presented(_smithy(), GameState(flags={"met"}))
    assert shown.paragraphs == ()
    assert shown.text.endswith("you are known here.")
    assert shown.choices == _smithy().choices


def test_the_play_loop_shows_paragraphs_for_the_current_state() -> None:
    scenes = {
        "a": Scene(
            "a",
            "A gate.",
            (Choice("Meet him", "smithy", effect=Effect(set_flags=(("met", True),))),),
        ),
        "smithy": _smithy(),
        "end": Scene("end", "End."),
    }
    buffer = io.StringIO()
    feed = iter(["1"])
    Game(
        _story(scenes),
        renderer=Renderer(buffer, color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
        commands=[],
    ).run()
    output = buffer.getvalue()
    assert "  He nods: you are known here." in output
    assert "He goes back to his work." not in output


# --------------------------------------------------------------------------- #
# Expansions and export
# --------------------------------------------------------------------------- #


def test_a_patch_appends_its_paragraphs_after_the_base_ones() -> None:
    base = _story({"smithy": _smithy()})
    extra = Paragraph(Condition(all_flags=("pack_flag",)), "From the pack.")
    pack = _story({"smithy": Scene("smithy", "New text.", paragraphs=(extra,))})
    merged = merge_stories(base, pack).scenes["smithy"]
    assert merged.paragraphs == (*_smithy().paragraphs, extra)
    # The base's paragraphs stay even under a replaced text.
    assert merged.text == "New text."


def test_paragraphs_round_trip_through_a_bundle() -> None:
    story = _story({"smithy": _smithy()})
    bundled = bundle_story(story)
    assert list(bundled["scenes"]["smithy"]) == ["text", "paragraphs", "choices"]
    assert bundled["scenes"]["smithy"]["paragraphs"][0] == {
        "if": {"all": ["met"]},
        "text": "He nods: you are known here.",
    }
    assert parse_bundle(bundled) == story


# --------------------------------------------------------------------------- #
# Analysis: the walk ignores them; the lint reads them
# --------------------------------------------------------------------------- #


def _gated_story(*paragraphs: Paragraph, **kw: Any) -> Story:
    return _story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice(
                        "go",
                        "b",
                        effect=Effect(set_flags=(("met", True),), add_items=("ring",)),
                    ),
                ),
                paragraphs=paragraphs,
            ),
            "b": Scene("b", "End."),
        },
        **kw,
    )


def test_the_walk_does_not_split_states_on_a_paragraph() -> None:
    plain = walk_states(_gated_story())
    cosmetic = walk_states(_gated_story(Paragraph(_MET, "x")))
    assert cosmetic.states_explored == plain.states_explored


def test_state_a_paragraph_reads_is_not_write_only() -> None:
    codes = {f.code for f in lint_story(_gated_story())}
    assert "write-only-flag" in codes
    read = _gated_story(
        Paragraph(Condition(all_flags=("met",), items=("ring",)), "x"),
    )
    assert "write-only-flag" not in {f.code for f in lint_story(read)}


def test_an_item_nothing_reads_is_still_observed_by_the_inventory_command() -> None:
    # The default `inventory` command lists
    # every item held, so a flavour item no condition reads is not write-only
    # -- with no status addon and no paragraph naming it.
    found = lint_story(_gated_story())
    assert not [f for f in found if "ring" in f.message]


def test_a_var_a_paragraph_reads_is_not_write_only() -> None:
    story = _gated_story(
        Paragraph(Condition(var_checks=(VarCheck("gold", "gt", 0),)), "x"),
        initial=InitialState(vars=(("gold", 3),)),
    )
    assert "write-only-var" not in {f.code for f in lint_story(story)}


def test_a_paragraph_naming_unset_state_is_reported_in_place() -> None:
    story = _gated_story(
        Paragraph(
            Condition(
                all_flags=("mett", "met"),
                none_flags=("mett",),
                items=("rign",),
                var_checks=(VarCheck("fame", "gte", 1),),
            ),
            "x",
        ),
        addons=(AddonSpec("status", {"flags": ["met"]}),),
    )
    findings = [f for f in lint_story(story) if f.code == "prose-reads-unset"]
    assert [f.message for f in findings] == [
        "scene 'a' paragraph 0 reads flag 'mett', which nothing ever sets -- a "
        "typo, or a renamed one?",
        "scene 'a' paragraph 0 reads item 'rign', which nothing ever sets -- a "
        "typo, or a renamed one?",
        "scene 'a' paragraph 0 reads var 'fame', which nothing ever sets -- a "
        "typo, or a renamed one?",
    ]
    assert {f.scene for f in findings} == {"a"}


# --------------------------------------------------------------------------- #
# The MCP tools
# --------------------------------------------------------------------------- #


def _write(root: Path, scenes: dict[str, Any]) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a"}), encoding="utf-8"
    )
    return str(root)


_RAW: dict[str, Any] = {
    "a": {
        "text": "A gate.",
        "paragraphs": [{"if": {"all": ["met"]}, "text": "A friend waves."}],
        "choices": [
            {
                "label": "Meet",
                "goto": "a",
                "once": True,
                "effect": {"flags": {"met": True}},
            },
            {"label": "Go", "goto": "b"},
        ],
    },
    "b": {"text": "End."},
}


def test_play_path_shows_which_paragraphs_fire(tmp_path: Path) -> None:
    path = _write(tmp_path, _RAW)
    result = tools.play_path(path, [0])
    assert result["steps"][0]["paragraphs_shown"] == []
    assert result["now"]["paragraphs_shown"] == [0]
    assert "A gate.\n\n  A friend waves." in result["now"]["screen"]
    # A scene with no paragraphs says nothing about them.
    assert "paragraphs_shown" not in tools.play_path(path, [0, 1])["now"]


def test_the_overview_counts_paragraphs_and_lists_their_reads(tmp_path: Path) -> None:
    result = reading.overview(Path(_write(tmp_path, _RAW)), [])
    assert result["scenes"][0]["paragraphs"] == 1
    assert "paragraphs" not in result["scenes"][1]
    assert result["state"]["flags"] == [
        {"name": "met", "set_by": ["a#0"], "read_by": ["a paragraph 0"]}
    ]


def test_write_scene_takes_paragraphs(tmp_path: Path) -> None:
    path = _write(tmp_path, _RAW)
    result = tools.write_scene(
        path,
        "b",
        "End.",
        paragraphs=[{"if": {"all": ["met"]}, "text": "Your friend sees you off."}],
    )
    assert result["ok"] is True
    written = json.loads((tmp_path / "scenes" / "s.json").read_text(encoding="utf-8"))
    assert written["b"]["paragraphs"][0]["text"] == "Your friend sees you off."
    shown = tools.read_scene(path, "b")["scene"]
    assert shown["paragraphs"] == [
        {"if": {"all": ["met"]}, "text": "Your friend sees you off."}
    ]


def test_a_bad_paragraph_points_at_the_paragraphs_topic() -> None:
    assert results.topic_for("scene 'b' paragraph 0: paragraph 'text' ...") == (
        "paragraphs"
    )


def test_preview_expansion_lists_appended_paragraphs(tmp_path: Path) -> None:
    base = _write(tmp_path / "base", _RAW)
    pack = tmp_path / "pack"
    (pack / "scenes").mkdir(parents=True)
    (pack / "scenes" / "p.json").write_text(
        json.dumps(
            {"a": {"text": "", "paragraphs": [{"if": {"none": ["met"]}, "text": "?"}]}}
        ),
        encoding="utf-8",
    )
    (pack / "meta.json").write_text(
        json.dumps({"title": "P", "start": "a"}), encoding="utf-8"
    )
    result = tools.preview_expansion(base, [str(pack)])
    assert result["patches"] == ["a: appends paragraph 1"]
