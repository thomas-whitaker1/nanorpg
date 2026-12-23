"""Direct model parsing: malformed content raises clear ContentErrors."""

from __future__ import annotations

import pytest

from nanorpg.engine.models import (
    AddonSpec,
    Choice,
    Condition,
    ContentError,
    Effect,
    Scene,
)


def test_addon_spec_parses_a_bare_name_string() -> None:
    spec = AddonSpec.from_dict("undo")
    assert spec == AddonSpec("undo")
    assert spec.options == {}


def test_addon_spec_parses_an_object_with_options() -> None:
    spec = AddonSpec.from_dict({"name": "status", "vars": ["hp"]})
    assert spec.name == "status"
    assert spec.options == {"vars": ["hp"]}


def test_addon_spec_rejects_a_non_string_non_object_entry() -> None:
    with pytest.raises(ContentError, match=r"name string or an object"):
        AddonSpec.from_dict(7)


def test_addon_spec_object_requires_a_string_name() -> None:
    with pytest.raises(ContentError, match=r"addon entry 'name' must be a string"):
        AddonSpec.from_dict({"vars": ["hp"]})


def test_condition_rejects_unknown_operator() -> None:
    with pytest.raises(ContentError, match=r"unknown operator 'between'"):
        Condition.from_dict({"vars": {"gold": {"between": 5}}})


def test_condition_rejects_unknown_field() -> None:
    with pytest.raises(ContentError, match=r"unknown field"):
        Condition.from_dict({"anyy": ["flag"]})


def test_effect_rejects_unknown_var_operator() -> None:
    with pytest.raises(ContentError, match=r"expected 'inc' or 'set'"):
        Effect.from_dict({"vars": {"gold": {"mul": 2}}})


def test_number_field_rejects_booleans() -> None:
    # `true` is an int subclass; it must not be read as a number.
    with pytest.raises(ContentError, match=r"must be a number"):
        Condition.from_dict({"vars": {"gold": {"eq": True}}})


def test_number_fields_reject_values_a_float_cannot_hold() -> None:
    # json.loads yields these from `NaN` and from a 400-digit literal; either
    # would crash arithmetic or formatting much later, in play.
    with pytest.raises(ContentError, match=r"effect var 'g' must be a finite"):
        Effect.from_dict({"vars": {"g": {"set": int("9" * 400)}}})
    with pytest.raises(ContentError, match=r"condition var 'g' must be a finite"):
        Condition.from_dict({"vars": {"g": {"gte": float("nan")}}})


def test_flag_value_must_be_boolean() -> None:
    with pytest.raises(ContentError, match=r"must be true or false"):
        Effect.from_dict({"flags": {"lit": "yes"}})


def test_choice_requires_label_and_goto() -> None:
    with pytest.raises(ContentError, match=r"missing required field 'goto'"):
        Choice.from_dict({"label": "go"})


def test_scene_requires_text() -> None:
    with pytest.raises(ContentError, match=r"missing required field 'text'"):
        Scene.from_dict("room", {"choices": []})


def test_every_bad_field_of_a_scene_is_reported_together() -> None:
    raw = {"text": 5, "art": 6, "choices": "nope"}
    with pytest.raises(ContentError) as excinfo:
        Scene.from_dict("room", raw)
    assert [p.message for p in excinfo.value.problems] == [
        "scene 'room' 'text' must be a string (got 5)",
        "scene 'room' 'art' must be a string (got 6)",
        "scene 'room' 'choices' must be a list (got 'nope')",
    ]


def test_scene_choices_must_be_a_list() -> None:
    with pytest.raises(ContentError, match=r"'choices' must be a list"):
        Scene.from_dict("room", {"text": "hi", "choices": {"not": "a list"}})


def test_choice_error_is_prefixed_with_scene_and_index() -> None:
    raw = {"text": "hi", "choices": [{"label": "ok", "goto": "x"}, {"goto": "y"}]}
    with pytest.raises(ContentError, match=r"scene 'room' choice 1:.*'label'"):
        Scene.from_dict("room", raw)


def test_non_object_where_object_expected_raises() -> None:
    with pytest.raises(ContentError, match=r"effect must be an object"):
        Effect.from_dict(["not", "an", "object"])


def test_non_string_where_string_expected_raises() -> None:
    with pytest.raises(ContentError, match=r"'text' must be a string"):
        Scene.from_dict("room", {"text": 5})


def test_non_string_list_where_string_list_expected_raises() -> None:
    with pytest.raises(ContentError, match=r"'items' must be a list of strings"):
        Condition.from_dict({"items": [1, 2]})


def test_well_formed_scene_round_trips() -> None:
    scene = Scene.from_dict(
        "room",
        {
            "art": "pic",
            "text": "A room.",
            "choices": [
                {
                    "label": "take",
                    "goto": "room",
                    "once": True,
                    "effect": {"items": {"add": ["key"]}, "vars": {"n": {"inc": 1}}},
                    "if": {"all": ["seen"], "vars": {"n": {"lt": 3}}},
                }
            ],
        },
    )
    assert scene.art == "pic"
    (choice,) = scene.choices
    assert choice.once is True
    assert choice.effect is not None
    assert choice.effect.add_items == ("key",)
    assert choice.effect.var_ops[0].name == "n"
    assert choice.effect.var_ops[0].op == "inc"
    assert choice.condition is not None
    assert choice.condition.all_flags == ("seen",)


def test_choice_parses_locked_text() -> None:
    choice = Choice.from_dict(
        {"label": "Enter", "goto": "inside", "locked": "The door is barred."}
    )
    assert choice.locked == "The door is barred."


def test_choice_locked_defaults_to_none() -> None:
    assert Choice.from_dict({"label": "go", "goto": "x"}).locked is None


def test_choice_locked_must_be_a_string() -> None:
    with pytest.raises(ContentError, match=r"'locked' must be a string"):
        Choice.from_dict({"label": "go", "goto": "x", "locked": 5})


# --------------------------------------------------------------------------- #
# Printable-ASCII enforcement on the fields ensure_str never sees: JSON keys.
# --------------------------------------------------------------------------- #


def test_scene_id_must_be_printable() -> None:
    # The id arrives as a JSON key -- from a scene file or a bundle -- so no
    # ensure_str has vetted it, yet every message and report quotes it back.
    with pytest.raises(ContentError, match=r"scene id contains a control character"):
        Scene.from_dict("a\033[2J", {"text": "Hi."})


def test_condition_var_name_must_be_printable() -> None:
    with pytest.raises(
        ContentError, match=r"condition var name contains a control character"
    ):
        Condition.from_dict({"vars": {"gold\033[2J": {"gte": 5}}})


def test_effect_flag_name_must_be_printable() -> None:
    with pytest.raises(
        ContentError, match=r"effect flag name contains a control character"
    ):
        Effect.from_dict({"flags": {"seen\033[2J": True}})


def test_effect_var_name_must_be_printable() -> None:
    with pytest.raises(
        ContentError, match=r"effect var name contains a control character"
    ):
        Effect.from_dict({"vars": {"gold\033[2J": {"inc": 1}}})


def test_scene_text_and_choice_labels_must_be_printable() -> None:
    with pytest.raises(ContentError, match=r"'text' contains a control character"):
        Scene.from_dict("a", {"text": "Boo!\033[2J"})
    with pytest.raises(ContentError, match=r"'label' contains a control character"):
        Choice.from_dict({"label": "go\033[2J", "goto": "x"})
    with pytest.raises(ContentError, match=r"'locked' contains a control character"):
        Choice.from_dict({"label": "go", "goto": "x", "locked": "barred\033[2J"})


def test_prose_may_still_span_lines() -> None:
    # Newlines are how a scene makes paragraphs; the check must not cost that.
    assert Scene.from_dict("a", {"text": "One.\n\nTwo."}).text == "One.\n\nTwo."
