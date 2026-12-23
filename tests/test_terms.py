"""Terms: `{name}` in prose, filled from a meta.json-declared, case-ordered term.

Covers the whole surface: the brace syntax, parsing a term, resolving it,
the play loop, validation, expansions, export, the lint, and the MCP tools.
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
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import (
    Choice,
    Condition,
    ContentError,
    Effect,
    Paragraph,
    Scene,
    Story,
    Term,
    TermCase,
    ValidationError,
    VarCheck,
    fill_terms,
    parse_terms,
    term_refs,
)
from nanorpg.engine.prose import presented, scene_text, term_text
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import GameState
from nanorpg.engine.validator import validate
from nanorpg_mcp import reading, results, tools

_TITLE = Term(
    "title",
    (
        TermCase(Condition(all_flags=("crowned",)), "Your Majesty"),
        TermCase(Condition(var_checks=(VarCheck("renown", "gte", 3),)), "my lord"),
    ),
    "stranger",
)


def _story(scenes: dict[str, Scene], terms: tuple[Term, ...] = (_TITLE,)) -> Story:
    return Story("T", "a", scenes, {}, terms=terms)


def _gate() -> Scene:
    return Scene(
        "a",
        "Welcome, {title}.",
        (
            Choice(
                "Kneel, {title}", "a", effect=Effect(set_flags=(("crowned", True),))
            ),
            Choice(
                "Enter the hall",
                "a",
                condition=Condition(all_flags=("pass",)),
                locked="Not for a {title}.",
            ),
        ),
    )


# --------------------------------------------------------------------------- #
# The brace syntax
# --------------------------------------------------------------------------- #


def test_term_refs_finds_names_and_skips_escaped_braces() -> None:
    assert term_refs("{a} {{b}} {c_2} {a}") == ("a", "c_2", "a")


def test_fill_terms_substitutes_and_unescapes() -> None:
    assert fill_terms("{{x}} {t}, }}", {"t": "Sir"}) == "{x} Sir, }"


@pytest.mark.parametrize(
    "raw",
    [
        {"text": "a { b"},
        {"text": "a } b"},
        {"text": "{1st}"},
        {"text": "t", "paragraphs": [{"if": {}, "text": "{ no }"}]},
        {"text": "t", "choices": [{"label": "go {", "goto": "a"}]},
        {"text": "t", "choices": [{"label": "go", "goto": "a", "locked": "}"}]},
    ],
)
def test_a_stray_brace_in_prose_is_refused_at_parse_time(raw: dict[str, Any]) -> None:
    with pytest.raises(ContentError, match="stray brace"):
        Scene.from_dict("a", raw)


def test_escaped_braces_parse() -> None:
    assert Scene.from_dict("a", {"text": "{{ and }}"}).text == "{{ and }}"


# --------------------------------------------------------------------------- #
# Parsing a term
# --------------------------------------------------------------------------- #


def test_terms_parse_in_order() -> None:
    raw = {
        "title": {
            "cases": [
                {"if": {"all": ["crowned"]}, "text": "Your Majesty"},
                {"if": {"vars": {"renown": {"gte": 3}}}, "text": "my lord"},
            ],
            "else": "stranger",
        },
        "realm": {"else": "Avel"},
    }
    assert parse_terms(raw) == (_TITLE, Term("realm", (), "Avel"))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "meta.json 'terms' must be an object"),
        ({"two words": {"else": "x"}}, "must be one word"),
        ({"9lives": {"else": "x"}}, "must be one word"),
        ({"badé": {"else": "x"}}, "non-ASCII"),
        ({"t": {}}, "missing required field 'else'"),
        ({"t": {"else": "x", "default": "y"}}, "unknown field"),
        ({"t": {"else": "{x}"}}, "cannot contain a brace"),
        ({"t": {"else": "x", "cases": {}}}, "'cases' must be a list"),
        ({"t": {"else": "x", "cases": ["Sir"]}}, "case 0 must be an object"),
        (
            {"t": {"else": "x", "cases": [{"text": "Sir"}]}},
            "missing required field 'if'",
        ),
        ({"t": {"else": "x", "cases": [{"if": {}}]}}, "missing required field 'text'"),
        ({"t": {"else": "x", "cases": [{"if": {}, "text": "}"}]}}, "a brace"),
        ({"t": {"else": "x", "cases": [{"if": {"al": []}, "text": "y"}]}}, "unknown"),
    ],
)
def test_a_bad_term_is_refused(raw: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        parse_terms(raw)


# --------------------------------------------------------------------------- #
# Resolving and showing
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("state", "word"),
    [
        (GameState(), "stranger"),
        (GameState(vars={"renown": 3}), "my lord"),
        # The first case that holds wins, even when a later one holds too.
        (GameState(flags={"crowned"}, vars={"renown": 3}), "Your Majesty"),
    ],
)
def test_the_first_case_that_holds_wins(state: GameState, word: str) -> None:
    assert term_text(_TITLE, state) == word


def test_presented_fills_text_labels_and_locked_hints() -> None:
    shown = presented(_gate(), GameState(vars={"renown": 5}), (_TITLE,))
    assert shown.text == "Welcome, my lord."
    assert [c.label for c in shown.choices] == ["Kneel, my lord", "Enter the hall"]
    assert [c.locked for c in shown.choices] == [None, "Not for a my lord."]


def test_scene_text_fills_terms_in_paragraphs_too() -> None:
    scene = Scene("a", "Hi.", paragraphs=(Paragraph(Condition(), "Bye, {title}."),))
    assert scene_text(scene, GameState(), (_TITLE,)) == "Hi.\n\nBye, stranger."


def test_the_play_loop_reads_terms_as_the_state_changes() -> None:
    buffer = io.StringIO()
    feed = iter(["1"])
    Game(
        _story({"a": _gate()}),
        renderer=Renderer(buffer, color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
        commands=[],
    ).run()
    output = buffer.getvalue()
    assert "Welcome, stranger." in output
    assert "1) Kneel, stranger" in output
    assert "Welcome, Your Majesty." in output


# --------------------------------------------------------------------------- #
# Validation, expansions, export
# --------------------------------------------------------------------------- #


def test_an_unknown_term_is_a_located_validation_error() -> None:
    scene = Scene(
        "a",
        "Hi {titel} and {titel}.",
        (Choice("{zzz}", "a", locked="{titel}"),),
        paragraphs=(Paragraph(Condition(), "{nope}"),),
    )
    with pytest.raises(ValidationError) as caught:
        validate(_story({"a": scene}))
    problems = caught.value.problems
    assert [(p.code, p.scene, p.choice) for p in problems] == [
        ("unknown-term", "a", None),
        ("unknown-term", "a", None),
        ("unknown-term", "a", 0),
        ("unknown-term", "a", 0),
    ]
    assert problems[0].message == (
        "scene 'a' text uses unknown term {titel} (did you mean {title}?); "
        "declare it in meta.json's 'terms', or write {{ and }} for literal braces"
    )
    assert "paragraph 0 uses unknown term {nope};" in problems[1].message
    assert "choice 0 label uses unknown term {zzz};" in problems[2].message
    assert "choice 0 'locked' uses unknown term {titel}" in problems[3].message


def test_a_story_without_terms_refuses_any_term() -> None:
    with pytest.raises(ValidationError, match="unknown term"):
        validate(_story({"a": _gate()}, terms=()))


def test_meta_json_declares_terms(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps({"a": {"text": "Hi, {realm}."}}), encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a", "terms": {"realm": {"else": "Avel"}}}),
        encoding="utf-8",
    )
    assert load_story(tmp_path).terms == (Term("realm", (), "Avel"),)


def test_a_pack_may_add_terms_and_use_the_base_ones() -> None:
    base = _story({"a": _gate()})
    realm = Term("realm", (), "Avel")
    pack = _story({"b": Scene("b", "{realm} greets its {title}.")}, terms=(realm,))
    merged = merge_stories(base, pack)
    assert merged.terms == (_TITLE, realm)
    validate(merged)


def test_a_pack_may_not_change_a_base_term() -> None:
    pack = _story({}, terms=(Term("title", (), "friend"),))
    with pytest.raises(ContentError, match=r"redeclares term\(s\) 'title'"):
        merge_stories(_story({"a": _gate()}), pack)


def test_terms_round_trip_through_a_bundle() -> None:
    story = _story({"a": _gate()}, terms=(_TITLE, Term("realm", (), "Avel")))
    bundled = bundle_story(story)
    assert bundled["terms"]["realm"] == {"else": "Avel"}
    assert bundled["terms"]["title"]["cases"][0] == {
        "if": {"all": ["crowned"]},
        "text": "Your Majesty",
    }
    assert parse_bundle(bundled) == story
    assert "terms" not in bundle_story(_story({"a": Scene("a", "x")}, terms=()))


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #


def test_the_walk_does_not_split_states_on_a_term() -> None:
    scenes = {
        "a": Scene(
            "a",
            "Hi {title}.",
            (Choice("crown", "b", effect=Effect(set_flags=(("crowned", True),))),),
        ),
        "b": Scene("b", "End, {title}."),
    }
    with_term = walk_states(_story(scenes))
    without = walk_states(
        _story({k: Scene(k, "x", s.choices) for k, s in scenes.items()})
    )
    assert with_term.states_explored == without.states_explored


def test_the_lint_reads_term_cases_and_names_unused_terms() -> None:
    scenes = {
        "a": Scene(
            "a",
            "Hi {title}.",
            (Choice("crown", "a", effect=Effect(set_flags=(("crowned", True),))),),
        )
    }
    story = _story(scenes, terms=(_TITLE, Term("realm", (), "Avel")))
    findings = lint_story(story)
    codes = [f.code for f in findings]
    # `crowned` is read by the term, so it is not write-only.
    assert "write-only-flag" not in codes
    unset = [f for f in findings if f.code == "prose-reads-unset"]
    assert [(f.message, f.scene) for f in unset] == [
        (
            "term 'title' case 1 reads var 'renown', which nothing ever sets -- a "
            "typo, or a renamed one?",
            None,
        )
    ]
    [unused] = [f for f in findings if f.code == "unused-term"]
    assert unused.message == (
        "term {realm} is declared in meta.json but no text uses it -- a renamed term?"
    )


def test_a_term_used_only_in_a_label_or_hint_is_used() -> None:
    story = _story(
        {
            "a": Scene(
                "a",
                "x",
                (
                    Choice("{title}", "a", condition=Condition(all_flags=("f",))),
                    Choice("go", "a", locked="{realm}", condition=Condition()),
                ),
                paragraphs=(Paragraph(Condition(), "{land}"),),
            )
        },
        terms=(_TITLE, Term("realm", (), "x"), Term("land", (), "y")),
    )
    assert "unused-term" not in {f.code for f in lint_story(story)}


# --------------------------------------------------------------------------- #
# The MCP tools
# --------------------------------------------------------------------------- #


def _write(root: Path, scenes: dict[str, Any], **meta: Any) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a", **meta}), encoding="utf-8"
    )
    return str(root)


_RAW_TERMS: dict[str, Any] = {
    "title": {"cases": [{"if": {"all": ["crowned"]}, "text": "Sire"}], "else": "you"}
}
_RAW_SCENES: dict[str, Any] = {
    "a": {
        "text": "Hail, {title}.",
        "choices": [
            {
                "label": "Crown {title}",
                "goto": "b",
                "effect": {"flags": {"crowned": True}},
            }
        ],
    },
    "b": {"text": "Long live {title}."},
}


def test_play_path_shows_text_and_labels_with_terms_filled(tmp_path: Path) -> None:
    path = _write(tmp_path, _RAW_SCENES, terms=_RAW_TERMS)
    start = tools.play_path(path, [])
    assert start["now"]["terms"] == {"title": "you"}
    assert start["now"]["offered"] == ["0: 'Crown you' -> b [effect]"]
    assert "Hail, you." in start["now"]["screen"]
    end = tools.play_path(path, [0])
    assert end["steps"][0]["text"] == "Hail, you."
    assert end["steps"][0]["chose"] == "0: 'Crown you' -> b [effect]"
    assert end["now"]["terms"] == {"title": "Sire"}
    assert "Long live Sire." in end["now"]["screen"]


def test_play_path_names_no_terms_for_a_story_without_any(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "x"}})
    assert "terms" not in tools.play_path(path, [])["now"]


def test_set_story_info_writes_and_removes_terms(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "Hail, {title}."}})
    assert tools.check_story(path)["problems"][0]["code"] == "unknown-term"
    result = tools.set_story_info(path, terms=_RAW_TERMS)
    assert result["ok"] is True
    assert result["changed"] == ["terms"]
    # The unknown term is gone; what is left is that nothing sets `crowned`.
    assert [p["code"] for p in result["problems"]] == ["prose-reads-unset"]
    overview = reading.overview(Path(path), [])
    assert overview["terms"] == _RAW_TERMS
    assert overview["state"]["flags"] == [
        {"name": "crowned", "set_by": [], "read_by": ["term title case 0"]}
    ]
    cleared = tools.set_story_info(path, terms={})
    assert "terms" not in cleared["now_set"]
    assert [p["code"] for p in cleared["problems"]] == ["unknown-term"]


def test_a_bad_term_is_refused_before_writing(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "x"}})
    result = tools.set_story_info(path, terms={"title": {"cases": []}})
    assert result["ok"] is False
    assert "missing required field 'else'" in result["problems"][0]["message"]
    assert "terms" not in json.loads((tmp_path / "meta.json").read_text("utf-8"))


def test_preview_expansion_lists_the_terms_a_pack_adds(tmp_path: Path) -> None:
    base = _write(tmp_path / "base", _RAW_SCENES, terms=_RAW_TERMS)
    pack = _write(
        tmp_path / "pack",
        {"c": {"text": "{realm}"}},
        terms={"realm": {"else": "Avel"}},
    )
    assert tools.preview_expansion(base, [pack])["patches"] == ["adds term {realm}"]


def test_a_term_error_points_at_the_terms_topic() -> None:
    assert results.topic_for("meta.json term 't' is missing ...") == "terms"
