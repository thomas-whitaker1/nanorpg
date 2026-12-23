"""Exclusive groups: declaring them in meta.json, and proving them.

A group says at most one (or exactly one) of its flags and items is ever set.
Covers parsing, the loader, expansions, bundles, the ``group-broken`` proof
and the MCP tools.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.engine.analysis import lint_story
from nanorpg.engine.analysis.groups import group_broken
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import (
    ContentError,
    Group,
    InitialState,
    Scene,
    Story,
    parse_groups,
)
from nanorpg_mcp import reading, tools


def _scenes(raw: dict[str, Any]) -> dict[str, Scene]:
    return {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}


def _story(
    raw: dict[str, Any],
    groups: dict[str, Any],
    initial: dict[str, Any] | None = None,
) -> Story:
    return Story(
        "T",
        "a",
        _scenes(raw),
        {},
        initial=InitialState.from_dict(initial or {}),
        groups=parse_groups(groups),
    )


def _go(goto: str = "a", **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _one(*choices: dict[str, Any]) -> dict[str, Any]:
    return {"a": {"text": "t", "choices": [*choices, _go("end")]}, "end": {"text": "e"}}


SPOUSE = {"spouse": {"flags": ["anna", "bert", "cara"]}}

# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #


def test_a_group_parses() -> None:
    groups = parse_groups(
        {
            "spouse": {"flags": ["anna", "bert"]},
            "title": {"flags": ["count"], "items": ["crown"], "exactly_one": True},
        }
    )
    assert groups == (
        Group("spouse", ("anna", "bert")),
        Group("title", ("count",), ("crown",), exactly_one=True),
    )
    assert groups[0].to_dict() == {"flags": ["anna", "bert"]}
    assert Group("g", items=("a", "b")).to_dict() == {"items": ["a", "b"]}
    assert groups[1].to_dict() == {
        "flags": ["count"],
        "items": ["crown"],
        "exactly_one": True,
    }


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "meta.json 'groups' must be an object"),
        ({"g": []}, "group 'g' must be an object"),
        ({"g": {"flags": ["a", "b"], "only": 1}}, "unknown field"),
        ({"g": {"flags": ["a", "b", "a"]}}, "'flags' lists 'a' more than once"),
        ({"g": {"flags": ["a"]}}, "needs at least two members"),
        ({"g": {"items": ["a"], "flags": []}}, "needs at least two members"),
        ({"g": {"flags": ["a", "b"], "exactly_one": 1}}, "must be true or false"),
        (
            {"g": {"flags": ["a", "b"]}, "h": {"flags": ["b", "c"]}},
            "groups 'g' and 'h' both list flag 'b'",
        ),
        ({"g\x07": {"flags": ["a", "b"]}}, "group name contains a control"),
    ],
)
def test_a_bad_group_is_refused(raw: Any, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        parse_groups(raw)


def test_a_flag_and_an_item_may_share_a_name_across_groups() -> None:
    parse_groups({"g": {"flags": ["a", "b"]}, "h": {"items": ["a", "b"]}})


def _write(root: Path, scenes: dict[str, Any], **meta: Any) -> str:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a", **meta}), encoding="utf-8"
    )
    return str(root)


def test_the_loader_reads_groups(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "t"}}, groups=SPOUSE)
    assert load_story(Path(path)).groups == (Group("spouse", ("anna", "bert", "cara")),)


def test_the_loader_refuses_a_bad_group(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "t"}}, groups={"g": {"flags": ["a"]}})
    with pytest.raises(ContentError, match="needs at least two members"):
        load_story(Path(path))


# --------------------------------------------------------------------------- #
# Expansions and bundles
# --------------------------------------------------------------------------- #


def test_a_pack_adds_groups_and_members() -> None:
    base = _story({"a": {"text": "t"}}, SPOUSE)
    pack = _story(
        {"a": {"text": ""}},
        {
            "spouse": {"flags": ["anna", "dora"]},
            "envoy": {"items": ["seal", "ring"]},
        },
    )
    merged = merge_stories(base, pack)
    assert merged.groups == (
        Group("spouse", ("anna", "bert", "cara", "dora")),
        Group("envoy", (), ("seal", "ring")),
    )


def test_a_pack_cannot_change_exactly_one() -> None:
    base = _story({"a": {"text": "t"}}, SPOUSE)
    pack = _story(
        {"a": {"text": ""}},
        {"spouse": {"flags": ["anna", "dora"], "exactly_one": True}},
    )
    with pytest.raises(ContentError, match="different 'exactly_one'"):
        merge_stories(base, pack)


def test_a_pack_cannot_put_a_member_in_two_groups() -> None:
    base = _story({"a": {"text": "t"}}, SPOUSE)
    pack = _story({"a": {"text": ""}}, {"rival": {"flags": ["bert", "ed"]}})
    with pytest.raises(ContentError, match="groups 'spouse' and 'rival' both list"):
        merge_stories(base, pack)


def test_groups_round_trip_through_a_bundle() -> None:
    story = _story(
        {"a": {"text": "t"}},
        {**SPOUSE, "title": {"flags": ["c", "d"], "items": ["e"], "exactly_one": True}},
        initial={"flags": ["c"]},
    )
    bundle = bundle_story(story)
    assert bundle["groups"]["title"] == {
        "flags": ["c", "d"],
        "items": ["e"],
        "exactly_one": True,
    }
    assert parse_bundle(json.loads(json.dumps(bundle))) == story
    assert "groups" not in bundle_story(_story({"a": {"text": "t"}}, {}))


# --------------------------------------------------------------------------- #
# group-broken: the base case
# --------------------------------------------------------------------------- #


def test_a_story_without_groups_has_nothing_to_prove() -> None:
    assert group_broken(_story(_one(), {})) == []


def test_the_start_may_set_one_member() -> None:
    assert group_broken(_story(_one(), SPOUSE, {"flags": ["anna"]})) == []


def test_the_start_may_not_set_two() -> None:
    [finding] = group_broken(_story(_one(), SPOUSE, {"flags": ["anna", "cara"]}))
    assert finding.severity.value == "error"
    assert finding.message == (
        "meta.json 'initial' sets 'anna' and 'cara', both in group 'spouse', "
        "which allows at most one"
    )


def test_an_exactly_one_group_needs_a_member_at_the_start() -> None:
    groups = {"title": {"items": ["crown", "mitre"], "exactly_one": True}}
    [finding] = group_broken(_story(_one(), groups))
    assert "sets none of group 'title', which is exactly_one" in finding.message
    assert group_broken(_story(_one(), groups, {"items": ["mitre"]})) == []


# --------------------------------------------------------------------------- #
# group-broken: the inductive step
# --------------------------------------------------------------------------- #


def test_setting_a_member_while_another_is_set_breaks_the_group() -> None:
    wed = _go(effect={"flags": {"anna": True}})
    [finding] = group_broken(
        _story(
            _one(
                wed,
                _go(effect={"flags": {"bert": True}}, when={"none": ["anna", "cara"]}),
            ),
            SPOUSE,
        )
    )
    assert (finding.scene, finding.choice) == ("a", 0)
    assert finding.message == (
        "scene 'a' choice 0 can set 'anna' while 'bert' is set, breaking group "
        '\'spouse\'. Add "none": ["bert"] to its "if", or clear the other '
        "members in its effect."
    )


def test_a_gate_that_rules_out_the_others_keeps_the_group() -> None:
    wed = _go(effect={"flags": {"anna": True}}, **{"if": {"none": ["bert", "cara"]}})
    other = _go(effect={"flags": {"bert": True}}, when={"none": ["anna", "cara"]})
    assert group_broken(_story(_one(wed, other), SPOUSE)) == []


def test_clearing_the_others_in_the_same_effect_keeps_the_group() -> None:
    swap = _go(effect={"flags": {"anna": True, "bert": False, "cara": False}})
    assert group_broken(_story(_one(swap), SPOUSE)) == []


def test_an_item_group_is_proved_too() -> None:
    # G1: the step must cover items, not just flags.
    groups = {"seal": {"items": ["ring", "signet"]}}
    take = _go(effect={"items": {"add": ["ring"]}})
    [finding] = group_broken(
        _story(
            _one(take, _go(effect={"items": {"add": ["signet"], "remove": ["ring"]}})),
            groups,
        )
    )
    assert finding.message == (
        "scene 'a' choice 0 can set item 'ring' while item 'signet' is set, "
        "breaking group 'seal'. Make its \"if\" rule that out, or clear the "
        "other members in its effect."
    )
    swap = _go(effect={"items": {"add": ["ring"], "remove": ["signet"]}})
    assert group_broken(_story(_one(swap), groups)) == []


def test_one_effect_setting_two_members_breaks_the_group() -> None:
    both = _go(effect={"flags": {"anna": True, "bert": True}})
    [finding] = group_broken(_story(_one(both), SPOUSE))
    assert "sets both 'anna' and 'bert', breaking group 'spouse'" in finding.message


def test_clearing_the_only_member_breaks_exactly_one() -> None:
    groups = {"title": {"flags": ["count", "duke"], "exactly_one": True}}
    resign = _go(effect={"flags": {"count": False}})
    [finding] = group_broken(_story(_one(resign), groups, {"flags": ["count"]}))
    assert finding.message == (
        "scene 'a' choice 0 can clear 'count' and leave group 'title' with no "
        "member set, but the group is exactly_one. Set another member in the "
        "same effect."
    )
    promote = _go(effect={"flags": {"count": False, "duke": True}})
    assert group_broken(_story(_one(promote), groups, {"flags": ["count"]})) == []


def test_a_var_gate_that_can_never_open_cannot_break_anything() -> None:
    # `x` is never written, so it is always 0 and `gte 1` never passes.
    wed = _go(effect={"flags": {"anna": True}}, **{"if": {"vars": {"x": {"gte": 1}}}})
    bert = _go(effect={"flags": {"bert": True}}, **{"if": {"none": ["anna", "cara"]}})
    assert group_broken(_story(_one(wed, bert), SPOUSE)) == []


def test_each_group_a_choice_breaks_is_named_once() -> None:
    groups = {"g": {"flags": ["a", "b"]}, "h": {"flags": ["c", "d"]}}
    both = _go(effect={"flags": {"a": True, "c": True}})
    found = group_broken(
        _story(_one(both, _go(effect={"flags": {"b": True, "d": True}})), groups)
    )
    assert [f.message.split(" breaking ")[1][:9] for f in found[:2]] == [
        "group 'g'",
        "group 'h'",
    ]


def test_a_choice_too_wide_to_prove_is_reported() -> None:
    keys = [f"f{i}" for i in range(17)]
    wed = _go(effect={"flags": {"anna": True}}, **{"if": {"all": keys}})
    sets = _go(effect={"flags": dict.fromkeys(keys, True)})
    [finding] = group_broken(_story(_one(wed, sets), SPOUSE))
    assert "read too many keys to prove it keeps them" in finding.message


def test_the_lint_runs_the_proof() -> None:
    story = _story(_one(_go(effect={"flags": {"anna": True, "bert": True}})), SPOUSE)
    assert [f.code for f in lint_story(story)].count("group-broken") == 1


# --------------------------------------------------------------------------- #
# MCP
# --------------------------------------------------------------------------- #


def test_set_story_info_writes_and_removes_groups(tmp_path: Path) -> None:
    path = _write(tmp_path, _one(_go(effect={"flags": {"anna": True, "bert": True}})))
    result = tools.set_story_info(path, groups=SPOUSE)
    assert result["ok"] is True
    assert result["changed"] == ["groups"]
    # Meta often lands before the scenes that keep the group: the
    # broken group is left to check_story, and the answer says so.
    assert "group-broken" not in [p["code"] for p in result["problems"]]
    assert result["deferred_to_check_story"] == 1
    assert "left to check_story" in result["next_steps"][-1]
    checked = tools.check_story(path)
    assert "group-broken" in [p["code"] for p in checked["problems"]]
    assert reading.overview(Path(path), [])["groups"] == SPOUSE
    cleared = tools.set_story_info(path, groups={})
    assert "groups" not in cleared["now_set"]


def test_a_bad_group_is_refused_before_writing(tmp_path: Path) -> None:
    path = _write(tmp_path, {"a": {"text": "t"}})
    result = tools.set_story_info(path, groups={"g": {"flags": ["only"]}})
    assert result["ok"] is False
    assert "needs at least two members" in result["problems"][0]["message"]
    assert "groups" not in json.loads((tmp_path / "meta.json").read_text("utf-8"))
