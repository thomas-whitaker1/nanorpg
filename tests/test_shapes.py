"""Unit tests for the shared JSON shape checks."""

from __future__ import annotations

import pytest

from nanorpg.engine.models import CONTENT_SHAPE, ContentError
from nanorpg.engine.save import SaveError
from nanorpg.engine.shapes import ShapeChecker, shown


def test_the_checker_raises_the_exception_it_was_bound_to() -> None:
    saves = ShapeChecker(SaveError)
    with pytest.raises(SaveError, match="a save field must be a string"):
        saves.ensure_str(7, "a save field")
    with pytest.raises(ContentError, match="some content must be a string"):
        CONTENT_SHAPE.ensure_str(7, "some content")


def test_accepted_values_are_returned_unchanged() -> None:
    assert CONTENT_SHAPE.ensure_dict({"a": 1}, "x") == {"a": 1}
    assert CONTENT_SHAPE.ensure_str("hi", "x") == "hi"
    assert CONTENT_SHAPE.ensure_str_list(["a", "b"], "x") == ("a", "b")
    assert CONTENT_SHAPE.ensure_list([1, "a"], "x") == [1, "a"]
    assert CONTENT_SHAPE.ensure_number(3, "x") == 3
    assert CONTENT_SHAPE.ensure_number(1.5, "x") == 1.5
    assert CONTENT_SHAPE.ensure_bool(False, "x") is False


@pytest.mark.parametrize(
    ("check", "value", "message"),
    [
        ("ensure_dict", [], "x must be an object"),
        ("ensure_str", 7, "x must be a string"),
        ("ensure_str_list", "abc", "x must be a list of strings"),
        ("ensure_str_list", ["a", 7], "x must be a list of strings"),
        ("ensure_list", {}, "x must be a list"),
        ("ensure_number", "3", "x must be a number"),
        ("ensure_number", float("nan"), "x must be a finite number"),
        ("ensure_number", float("inf"), "x must be a finite number"),
        ("ensure_number", -float("inf"), "x must be a finite number"),
        # json.loads happily yields a 400-digit int; a float cannot hold it.
        ("ensure_number", int("9" * 400), "x must be a finite number"),
        ("ensure_bool", 1, "x must be true or false"),
        # Content numbers stop at 2**52, where floats stop adding exactly.
        ("ensure_number", 2**52, "x is 4503599627370496, too large"),
        ("ensure_number", -(2.0**52), "between -4503599627370496 and"),
        ("ensure_number", 1e17, "too large"),
    ],
)
def test_rejected_values_name_what_was_wrong(
    check: str, value: object, message: str
) -> None:
    with pytest.raises(ContentError, match=message):
        getattr(CONTENT_SHAPE, check)(value, "x")


def test_check_keys_accepts_a_subset_of_what_is_allowed() -> None:
    CONTENT_SHAPE.check_keys({"a": 1}, {"a", "b"}, "thing")


def test_check_keys_names_the_offending_keys() -> None:
    with pytest.raises(ContentError, match=r"thing has unknown field\(s\): 'c', 'd'"):
        CONTENT_SHAPE.check_keys({"d": 1, "c": 2}, {"a"}, "thing")


def test_check_keys_can_drop_the_subject_and_rename_the_noun() -> None:
    # An addon's options are already prefixed with the addon name by the registry.
    with pytest.raises(ContentError, match=r"^unknown option\(s\): 'hp'$"):
        CONTENT_SHAPE.check_keys({"hp": 3}, {"vars"}, noun="option")


def test_a_number_check_rejects_bool() -> None:
    # bool is a subclass of int; `true` must never be read as 1.
    with pytest.raises(ContentError, match="x must be a number"):
        CONTENT_SHAPE.ensure_number(True, "x")


# --------------------------------------------------------------------------- #
# Printable-ASCII enforcement (principle 2, checked at parse time).
# --------------------------------------------------------------------------- #


def test_printable_text_passes_including_tabs_and_newlines() -> None:
    # Art and prose lay themselves out with tabs and newlines; those stay legal.
    CONTENT_SHAPE.check_printable(" !~\tone\ntwo", "x")


def test_a_control_character_is_named_by_code_and_position() -> None:
    with pytest.raises(
        ContentError,
        match=r"^x contains a control character \(0x1b\) at position 4; "
        r"only printable ASCII, tabs and newlines are allowed$",
    ):
        CONTENT_SHAPE.check_printable("safe\033[2J", "x")


def test_a_non_ascii_character_is_named_by_code_point() -> None:
    # A different message arm, and the offender is never quoted back -- printing
    # it would emit the very character being refused.
    with pytest.raises(
        ContentError,
        match=r"^x contains a non-ASCII character \(U\+2014\) at position 3",
    ):
        CONTENT_SHAPE.check_printable("an — dash", "x")


@pytest.mark.parametrize("value", ["\r", "\x00", "\x7f", "\x0c"])
def test_the_other_control_characters_are_refused_too(value: str) -> None:
    # Carriage return overwrites a line; NUL/DEL/form feed are display noise.
    with pytest.raises(ContentError, match="x contains a control character"):
        CONTENT_SHAPE.check_printable(value, "x")


def test_a_string_check_enforces_printability() -> None:
    with pytest.raises(ContentError, match="x contains a control character"):
        CONTENT_SHAPE.ensure_str("\033[2J", "x")


def test_a_string_list_check_enforces_printability_per_item() -> None:
    with pytest.raises(ContentError, match=r"x contains a control character \(0x1b\)"):
        CONTENT_SHAPE.ensure_str_list(["fine", "\033[2J"], "x")


def test_an_unknown_key_is_vetted_before_it_is_quoted_back() -> None:
    # check_keys names the offending keys, so a key carrying an escape sequence
    # would smuggle it into the error message the player sees.
    with pytest.raises(
        ContentError, match=r"unknown field name contains a control character"
    ):
        CONTENT_SHAPE.check_keys({"\033[2J": 1}, {"a"}, "thing")


def test_printability_raises_the_exception_the_checker_was_bound_to() -> None:
    saves = ShapeChecker(SaveError)
    with pytest.raises(SaveError, match="a save field contains a control character"):
        saves.ensure_str("\033[2J", "a save field")


@pytest.mark.parametrize(
    ("value", "named"),
    [
        (None, "null"),
        (True, "true"),
        (False, "false"),
        ([1], "a list"),
        ({"a": 1}, "an object"),
        (5, "5"),
        (2.5, "2.5"),
        ("yes", "'yes'"),
        ("caf\u00e9", r"'caf\xe9'"),
        ("x" * 40, "'" + "x" * 23 + "..."),
    ],
)
def test_a_found_value_is_named_briefly_and_in_ascii(value: object, named: str) -> None:
    assert shown(value) == named


def test_a_type_error_says_what_it_found() -> None:
    with pytest.raises(ContentError, match=r"x must be true or false \(got 'yes'\)"):
        CONTENT_SHAPE.ensure_bool("yes", "x")
    with pytest.raises(ContentError, match=r"list of strings \(got 7 in it\)"):
        CONTENT_SHAPE.ensure_str_list(["a", 7], "x")


def test_an_unknown_key_suggests_the_field_it_was_probably_meant_to_be() -> None:
    with pytest.raises(ContentError) as excinfo:
        CONTENT_SHAPE.check_keys({"txt": 1, "zzz": 2}, {"text", "art"}, "scene 'a'")
    assert str(excinfo.value) == (
        "scene 'a' has unknown field(s): 'txt' (did you mean 'text'?), 'zzz'"
    )


def test_a_number_just_inside_the_limit_is_accepted() -> None:
    assert CONTENT_SHAPE.ensure_number(2**52 - 1, "x") == 2**52 - 1
    assert CONTENT_SHAPE.ensure_number(-(2**52 - 1), "x") == -(2**52 - 1)
