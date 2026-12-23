"""The total-choices lint: a scene must offer something in every state."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from nanorpg.engine.analysis import lint_story
from nanorpg.engine.analysis.totality import not_total
from nanorpg.engine.models import InitialState, Scene, Story, parse_groups


def _go(goto: str = "end", **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(**{"if": gate}, **extra)


#: A scene that writes things, so the facts are not "never written".
_WRITER: dict[str, Any] = {
    "text": "w",
    "choices": [
        _go(
            "hub",
            effect={
                "flags": {"a": True, "b": True},
                "items": {"add": ["coin"]},
                "vars": {"x": {"inc": 1}, "f": {"inc": 0.5}},
            },
        )
    ],
}


def _story(
    *choices: dict[str, Any],
    groups: dict[str, Any] | None = None,
    initial: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> Story:
    raw = {
        "start": _WRITER,
        "hub": {"text": "h", "choices": list(choices)},
        "end": {"text": "e"},
        **(extra or {}),
    }
    return Story(
        "T",
        "start",
        {sid: Scene.from_dict(sid, body) for sid, body in raw.items()},
        {},
        initial=InitialState.from_dict(initial or {}),
        groups=parse_groups(groups or {}),
        check="regions",
    )


def _gaps(story: Story) -> list[str]:
    return [f.message for f in not_total(story)]


def _gap(story: Story) -> str:
    [finding] = not_total(story)
    assert finding.scene == "hub"
    assert finding.code == "not-total"
    return finding.message


@pytest.mark.parametrize(
    ("gate", "state"),
    [
        ({"all": ["a"]}, "'a' is unset"),
        ({"any": ["a", "b"]}, "'a' is unset and 'b' is unset"),
        ({"none": ["a"]}, "'a' is set"),
        ({"items": ["coin"]}, "item 'coin' is not held"),
        ({"count": {"flags": ["a", "b"], "gte": 2}}, "'a' is unset and 'b' is unset"),
        ({"vars": {"x": {"gte": 2}}}, "x is 0"),
    ],
    ids=["all", "any", "none", "items", "count", "vars"],
)
def test_each_construct_alone_can_leave_a_gap(gate: dict[str, Any], state: str) -> None:
    assert _gap(_story(_if(gate))) == (
        f"scene 'hub' offers no choice when {state}. Make the choices cover that "
        "case, or declare a region that rules it out."
    )


def test_a_when_gate_is_read_like_an_if() -> None:
    assert "when 'a' is unset." in _gap(_story(_go(when={"all": ["a"]})))


def test_an_unconditional_choice_makes_a_scene_total() -> None:
    assert _gaps(_story(_if({"all": ["a"]}), _go())) == []


def test_arms_that_cover_every_case_make_a_scene_total() -> None:
    assert _gaps(_story(_if({"all": ["a"]}), _if({"none": ["a"]}))) == []
    router = [
        _if({"vars": {"x": {"eq": 0}}}),
        _if({"vars": {"x": {"eq": 1}}}),
        _if({"vars": {"x": {"gte": 2}}}),
    ]
    assert _gaps(_story(*router)) == []


def test_the_reported_gap_is_the_first_in_a_fixed_order() -> None:
    # x only rises from 0, so "below 0" is impossible and is not the gap.
    router = [_if({"vars": {"x": {"eq": 0}}}), _if({"vars": {"x": {"eq": 1}}})]
    story = _story(*router)
    assert "when x is between 1 and" not in _gap(story)
    assert "when x is above 1 (e.g. 2)." in _gap(story)
    assert not_total(story) == not_total(story)
    [finding] = not_total(story)
    assert finding.state == (("var x", "above 1 (e.g. 2)"),)


def test_a_one_time_choice_does_not_count() -> None:
    # L1: the only unconditional choice is one-time, so it may be gone.
    message = _gap(_story(_go(once=True), _if({"all": ["a"]})))
    assert message == (
        "scene 'hub' offers no choice when 'a' is unset (one-time choice 0 does "
        "not count: it may already have been taken). Make the choices cover that "
        "case, or declare a region that rules it out."
    )


def test_a_scene_of_one_time_choices_strands_in_any_state() -> None:
    message = _gap(_story(_go(once=True), _go(once=True)))
    assert message.startswith(
        "scene 'hub' offers no choice in any state (one-time choices 0 and 1 do "
        "not count: they may already have been taken)."
    )


def test_a_gap_between_two_cut_points_is_found() -> None:
    # L2: f is not whole (it rises by 0.5), so (2, 3) is inhabited.
    arms = [_if({"vars": {"f": {"lte": 2}}}), _if({"vars": {"f": {"gte": 3}}})]
    assert "when f is between 2 and 3 (e.g. 2.5)." in _gap(_story(*arms))


def test_a_gap_at_a_cut_point_itself_is_found() -> None:
    arms = [_if({"vars": {"f": {"lt": 2}}}), _if({"vars": {"f": {"gt": 2}}})]
    assert "when f is 2." in _gap(_story(*arms))


def test_a_whole_var_has_no_gap_between_neighbours() -> None:
    arms = [_if({"vars": {"x": {"lte": 2}}}), _if({"vars": {"x": {"gte": 3}}})]
    assert _gaps(_story(*arms)) == []


def test_a_return_register_holds_only_what_callers_set() -> None:
    # sk_ret is only ever `set`, so it holds its start (0) or 1 or 2.
    calls = {
        "call1": {
            "text": "c",
            "choices": [_go("hub", effect={"vars": {"r": {"set": 1}}})],
        },
        "call2": {
            "text": "c",
            "choices": [_go("hub", effect={"vars": {"r": {"set": 2}}})],
        },
    }
    back = [_if({"vars": {"r": {"eq": 1}}}), _if({"vars": {"r": {"eq": 2}}})]
    assert "when r is 0." in _gap(_story(*back, extra=calls))
    started = _story(*back, extra=calls, initial={"vars": {"r": 1}})
    assert _gaps(started) == []


def test_a_group_can_make_a_scene_total() -> None:
    arms = [_if({"all": ["a"]}), _if({"all": ["b"]})]
    exactly = {"g": {"flags": ["a", "b"], "exactly_one": True}}
    assert _gaps(_story(*arms, groups=exactly, initial={"flags": ["a"]})) == []
    # At most one is not enough: neither may be set.
    at_most = {"g": {"flags": ["a", "b"]}}
    assert "when 'a' is unset and 'b' is unset." in _gap(_story(*arms, groups=at_most))


def test_exactly_one_read_in_part_still_allows_none_of_those() -> None:
    # L3: a title menu offering 15 of 16 titles strands the 16th.
    titles = [f"t{i:02}" for i in range(16)]
    menu = [_if({"all": [t]}) for t in titles[:15]]
    groups = {"title": {"flags": titles, "exactly_one": True}}
    message = _gap(_story(*menu, groups=groups, initial={"flags": ["t15"]}))
    assert "'t00' is unset" in message
    full = [*menu, _if({"all": ["t15"]})]
    assert _gaps(_story(*full, groups=groups, initial={"flags": ["t15"]})) == []


def test_too_many_combinations_are_reported_not_sampled() -> None:
    keys = [f"k{i}" for i in range(17)]
    gates = [_if({"all": [k]}) for k in keys]
    sets = {
        "set": {
            "text": "s",
            "choices": [_go(effect={"flags": dict.fromkeys(keys, True)})],
        }
    }
    [finding] = not_total(_story(*gates, extra=sets))
    assert finding.code == "not-total-undecided"
    assert finding.message.startswith(
        "scene 'hub' reads 131072 combinations of state in its conditions"
    )


def test_a_total_part_proves_a_scene_too_wide_to_try_whole() -> None:
    # Seventeen gated doors, and a pair on x that always offers one of them.
    keys = [f"k{i}" for i in range(17)]
    doors = [_if({"all": [k]}) for k in keys]
    pair = [_if({"vars": {"x": {"lt": 3}}}), _if({"vars": {"x": {"gte": 3}}})]
    sets = {
        "set": {
            "text": "s",
            "choices": [_go(effect={"flags": dict.fromkeys(keys, True)})],
        }
    }
    assert not_total(_story(*doors, *pair, extra=sets)) == []


def test_endings_and_exempt_scenes_are_not_linted() -> None:
    story = _story(_if({"all": ["a"]}))
    assert not_total(story, exempt=frozenset({"hub"})) == []


def test_a_whole_mode_story_is_not_linted() -> None:
    story = replace(_story(_if({"all": ["a"]})), check="whole")
    assert not_total(story) == []
    assert "not-total" not in [f.code for f in lint_story(story)]
    assert "not-total" in [f.code for f in lint_story(replace(story, check="regions"))]
