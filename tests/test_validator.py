"""Validator tests: dangling links, missing art, missing start, reachability."""

from __future__ import annotations

import pytest

from nanorpg.engine.models import Choice, Problem, Scene, Story, ValidationError
from nanorpg.engine.validator import reachable_scenes, unreachable, validate


def make_story(
    scenes: dict[str, Scene],
    *,
    start: str = "a",
    art: dict[str, str] | None = None,
) -> Story:
    return Story(title="T", start=start, scenes=scenes, art=art or {})


def test_valid_story_has_no_warnings() -> None:
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("go", "b"),)),
            "b": Scene("b", "B"),
        }
    )
    assert validate(story) == []


def test_dangling_goto_raises_naming_scene_and_target() -> None:
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (Choice("knock", "cottage_inside"), Choice("cellar", "celler")),
            )
        }
    )
    with pytest.raises(ValidationError) as excinfo:
        validate(story)
    assert "scene 'a' choice 1 -> goto 'celler' does not exist" in str(excinfo.value)


def test_missing_art_file_raises() -> None:
    story = make_story({"a": Scene("a", "A", art="cottage")}, art={})
    with pytest.raises(
        ValidationError, match=r"scene 'a' art 'cottage' file not found"
    ):
        validate(story)


def test_present_art_passes() -> None:
    story = make_story({"a": Scene("a", "A", art="cottage")}, art={"cottage": "/\\"})
    assert validate(story) == []


def test_missing_start_raises() -> None:
    story = make_story({"a": Scene("a", "A")}, start="nope")
    with pytest.raises(ValidationError, match=r"start scene 'nope' does not exist"):
        validate(story)


def test_unreachable_scene_is_a_warning_not_an_error() -> None:
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("go", "b"),)),
            "b": Scene("b", "B"),
            "orphan": Scene("orphan", "lonely"),
        }
    )
    assert validate(story) == ["unreachable scene 'orphan'"]


def test_scene_reachable_by_two_paths_is_not_flagged() -> None:
    # 'a' links to both 'b' and 'c', and 'c' also links to 'b', so 'b' is
    # queued twice -- exercises the "already seen" skip in reachability.
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("to b", "b"), Choice("to c", "c"))),
            "c": Scene("c", "C", (Choice("to b", "b"),)),
            "b": Scene("b", "B"),
        }
    )
    assert validate(story) == []


def test_reachable_scenes_returns_the_start_and_everything_linked_from_it() -> None:
    # The shared traversal the analysis layer reads too: the start is always in,
    # a scene reached by two paths appears once, and an orphan stays out.
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("to b", "b"), Choice("to c", "c"))),
            "c": Scene("c", "C", (Choice("to b", "b"),)),
            "b": Scene("b", "B"),
            "orphan": Scene("orphan", "lonely"),
        }
    )
    assert reachable_scenes(story) == {"a", "b", "c"}


def test_all_fatal_problems_reported_together() -> None:
    story = make_story(
        {"a": Scene("a", "A", (Choice("x", "missing1"), Choice("y", "missing2")))}
    )
    with pytest.raises(ValidationError) as excinfo:
        validate(story)
    message = str(excinfo.value)
    assert "missing1" in message
    assert "missing2" in message
    assert "2 problems" in message


def test_a_lone_problem_is_counted_in_the_singular() -> None:
    # The plural is a conditional expression, so branch coverage cannot see the
    # singular arm; only asserting the rendered wording verifies it.
    story = make_story({"a": Scene("a", "A", (Choice("x", "missing"),))})
    with pytest.raises(ValidationError) as excinfo:
        validate(story)
    message = str(excinfo.value)
    assert "1 problem:" in message
    assert "problems" not in message


def test_problems_carry_a_code_and_location() -> None:
    story = make_story(
        {"a": Scene("a", "A", (Choice("x", "a"), Choice("y", "gone")), art="pic")},
        start="nope",
    )
    with pytest.raises(ValidationError) as excinfo:
        validate(story)
    assert excinfo.value.problems == (
        Problem("start scene 'nope' does not exist", "missing-start", "nope"),
        Problem("scene 'a' art 'pic' file not found", "missing-art", "a"),
        Problem(
            "scene 'a' choice 1 -> goto 'gone' does not exist",
            "dangling-goto",
            "a",
            1,
        ),
    )


def test_unreachable_lists_orphan_ids_sorted() -> None:
    story = make_story(
        {"a": Scene("a", "A"), "z": Scene("z", "Z"), "m": Scene("m", "M")}
    )
    assert unreachable(story) == ["m", "z"]
