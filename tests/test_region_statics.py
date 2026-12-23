"""A region's static checks: reads, side entries, assume, arrivals."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from nanorpg.cli import main
from nanorpg.engine.analysis import lint_story
from nanorpg.engine.analysis.regions import (
    REGION_STARTS_CAP,
    live_at_entry,
    members,
    region_statics,
    static_findings,
)
from nanorpg.engine.models import InitialState, Scene, Story, parse_groups
from nanorpg_mcp import tools


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(
    raw: dict[str, Any],
    *,
    start: str = "hub",
    groups: dict[str, Any] | None = None,
    initial: dict[str, Any] | None = None,
) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(
        "T",
        start,
        scenes,
        {},
        initial=InitialState.from_dict(initial or {}),
        groups=parse_groups(groups or {}),
        check="regions",
    )


def _venue(
    region: dict[str, Any],
    inside: list[dict[str, Any]],
    *,
    way_in: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> Story:
    """A hub leading into a one-scene region `yard` that returns to the hub."""
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                way_in or _go("yard"),
                _go("end"),
                _go(
                    "hub",
                    effect={"flags": {"f": True, "g": True}, "items": {"add": ["key"]}},
                ),
            ],
        },
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"], **region},
            "choices": [*inside, _go("hub")],
        },
        "end": {"text": "e"},
        **(extra or {}),
    }
    return _story(raw)


def _codes(story: Story) -> list[str]:
    return [f.code for f in static_findings(story)]


def _only(story: Story, code: str) -> str:
    found = [f.message for f in static_findings(story) if f.code == code]
    assert len(found) == 1, static_findings(story)
    return found[0]


# --------------------------------------------------------------------------- #
# What a region reads on arrival
# --------------------------------------------------------------------------- #


def test_a_clean_region_has_no_findings() -> None:
    story = _venue({"reads": {"flags": ["f"]}}, [_if("hub", {"all": ["f"]})])
    assert static_findings(story) == []


def test_an_undeclared_read_is_an_error_with_the_value_to_paste() -> None:
    story = _venue(
        {"reads": {"vars": ["x"]}},
        [_if("hub", {"all": ["f"], "items": ["key"], "vars": {"x": {"gte": 1}}})],
    )
    found = [f for f in static_findings(story) if f.code == "region-undeclared-read"]
    assert [f.severity.value for f in found] == ["error", "error"]
    assert found[0].message == (
        "region 'yard' depends on flag 'f' on arrival (read by 'yard' choice 0) "
        'but does not declare it. Set its "reads" to {"flags": ["f"], "items": '
        '["key"], "vars": ["x"]}.'
    )
    assert "depends on item 'key'" in found[1].message


def test_an_unused_read_is_a_warning() -> None:
    story = _venue({"reads": {"flags": ["f", "stale"]}}, [_if("hub", {"all": ["f"]})])
    assert _only(story, "region-unused-read") == (
        "region 'yard' declares flag 'stale' in \"reads\", but nothing in the "
        'region reads it before it is overwritten. Set its "reads" to {"flags": '
        '["f"]}.'
    )


def test_a_key_written_on_the_way_in_is_not_read_on_arrival() -> None:
    # The scratch idiom: the entry's own choices overwrite it before any read.
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"]},
            "choices": [
                _go("in", effect={"flags": {"seen": False}, "vars": {"n": {"set": 0}}})
            ],
        },
        "in": {
            "text": "i",
            "choices": [
                _if("hub", {"none": ["seen"], "vars": {"n": {"eq": 0}}}),
                _go("in", effect={"flags": {"seen": True}}),
            ],
        },
        "end": {"text": "e"},
    }
    story = _story(raw)
    assert live_at_entry(story, "yard", members(story, "yard")).keys == frozenset()


def test_an_inc_reads_the_old_value() -> None:
    # R2: `inc` is not a kill, so x read after it is read on arrival.
    story = _venue(
        {"reads": {"vars": ["x"]}},
        [_go("gate", effect={"vars": {"x": {"inc": 1}}})],
        extra={
            "gate": {"text": "g", "choices": [_if("hub", {"vars": {"x": {"eq": 3}}})]}
        },
    )
    assert "region-undeclared-read" not in _codes(story)
    assert live_at_entry(story, "yard", members(story, "yard")).vars == {"x"}


def test_a_count_reads_its_names() -> None:
    # R1: a count over a flag is a read of that flag.
    story = _venue(
        {"reads": {"flags": ["f"]}},
        [_if("hub", {"count": {"flags": ["f"], "gte": 1}})],
    )
    assert static_findings(story) == []
    assert live_at_entry(story, "yard", members(story, "yard")).bits == {("flag", "f")}


def test_a_one_time_choice_reads_its_own_bit_without_a_declaration() -> None:
    story = _venue({}, [_go("hub", once=True)])
    live = live_at_entry(story, "yard", members(story, "yard"))
    assert live.bits == {("once", "yard#0")}
    assert static_findings(story) == []


# --------------------------------------------------------------------------- #
# Ways in
# --------------------------------------------------------------------------- #


def test_a_side_entry_is_an_error() -> None:
    # R5: hub jumps past the entry into its middle.
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("deep"), _go("end")]},
        "yard": {"text": "y", "region": {"exits": ["hub"]}, "choices": [_go("deep")]},
        "deep": {"text": "d", "choices": [_go("hub")]},
        "end": {"text": "e"},
        "lost": {"text": "l", "choices": [_go("deep")]},
    }
    found = [f for f in static_findings(_story(raw)) if f.code == "region-side-entry"]
    # 'lost' is linked from nowhere, so it cannot be a way in.
    assert [(f.scene, f.choice) for f in found] == [("hub", 1)]
    assert found[0].message.startswith(
        "scene 'hub' choice 1 leads into region 'yard' at 'deep', not at its entry"
    )


def test_a_way_into_a_shared_ending_is_no_side_entry() -> None:
    # Two regions (and the hub) lead to the same
    # ending without naming it as an exit. An ending cannot strand anyone and
    # is never a member, so no way into it is a side entry.
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("fleet"), _go("salt")]},
        "yard": {"text": "y", "region": {}, "choices": [_go("salt")]},
        "fleet": {
            "text": "f",
            "region": {"exits": ["hub"]},
            "choices": [_go("deck")],
        },
        "deck": {"text": "d", "choices": [_go("salt"), _go("hub")]},
        "salt": {"text": "the salt sea"},
    }
    assert static_findings(_story(raw)) == []
    # A choice-bearing scene shared the same way is still a side entry.
    raw["salt"] = {"text": "s", "choices": [_go("hub")]}
    found = [f for f in static_findings(_story(raw)) if f.code == "region-side-entry"]
    assert {(f.scene, f.choice) for f in found} >= {("hub", 2)}


def test_starting_inside_a_region_is_a_side_entry() -> None:
    raw = {
        "yard": {"text": "y", "region": {}, "choices": [_go("deep")]},
        "deep": {"text": "d", "choices": [_go("yard")]},
    }
    [finding] = static_findings(_story(raw, start="deep"))
    assert finding.code == "region-side-entry"
    assert finding.message.startswith(
        "the story starts at 'deep', inside region 'yard' but not at its entry."
    )


def test_an_exit_nothing_leads_to_is_a_warning() -> None:
    story = _venue({"exits": ["hub", "end"]}, [])
    assert _only(story, "region-exit-unreached").startswith(
        "region 'yard' declares exit 'end', but no scene in the region leads there."
    )


# --------------------------------------------------------------------------- #
# assume, discharged at every way in
# --------------------------------------------------------------------------- #

SHUT = {"reads": {"flags": ["f"]}, "assume": {"none": ["f"]}}
READ_F = [_if("hub", {"none": ["f"]}), _if("hub", {"all": ["f"]})]


def test_a_way_in_that_guarantees_assume_discharges_it() -> None:
    story = _venue(SHUT, READ_F, way_in=_if("yard", {"none": ["f"]}))
    assert static_findings(story) == []


def test_a_way_in_that_does_not_is_an_error() -> None:
    story = _venue(SHUT, READ_F)
    [finding] = static_findings(story)
    assert (finding.code, finding.scene, finding.choice) == (
        "region-assume-unmet",
        "hub",
        0,
    )
    assert finding.message == (
        "scene 'hub' choice 0 enters region 'yard', but it can lead in when 'f' "
        'is set, which the region\'s "assume" rules out. Gate that choice so it '
        'cannot lead in like that (or set what "assume" needs in its effect), or '
        'loosen the region\'s "assume".'
    )


def test_the_effect_of_the_way_in_counts() -> None:
    # R6: the gate says f is unset, but the effect sets it on the way in.
    sets = _if("yard", {"none": ["f"]}, effect={"flags": {"f": True}})
    assert _codes(_venue(SHUT, READ_F, way_in=sets)) == ["region-assume-unmet"]
    clears = _go("yard", effect={"flags": {"f": False}})
    assert _codes(_venue(SHUT, READ_F, way_in=clears)) == []


def test_a_when_gate_on_the_way_in_counts() -> None:
    # R7: `when` is a gate like `if`.
    assert _codes(_venue(SHUT, READ_F, way_in=_go("yard", when={"none": ["f"]}))) == []


def test_a_way_in_that_can_never_be_taken_needs_nothing() -> None:
    never_bits = _if("yard", {"all": ["f"], "none": ["f"]})
    assert _codes(_venue(SHUT, READ_F, way_in=never_bits)) == []
    # `zero` is never written: always 0, so `gte 1` never passes.
    never_vars = _if("yard", {"vars": {"zero": {"gte": 1}}})
    assert _codes(_venue(SHUT, READ_F, way_in=never_vars)) == []


def test_a_group_can_discharge_assume() -> None:
    # Holding `a` rules out `b`, which assume forbids.
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _if("yard", {"all": ["a"]}),
                _go("hub", effect={"flags": {"a": True, "b": False}}),
                _go("hub", effect={"flags": {"b": True, "a": False}}),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"flags": ["b"]},
                "assume": {"none": ["b"]},
            },
            "choices": [_if("hub", {"none": ["b"]})],
        },
        "end": {"text": "e"},
    }
    assert _codes(_story(raw, groups={"g": {"flags": ["a", "b"]}})) == []
    assert _codes(_story(raw)) == ["region-assume-unmet"]


VAR = {"reads": {"vars": ["x"]}, "assume": {"vars": {"x": {"gte": 1, "lte": 3}}}}
ROUTER = [
    _if("hub", {"vars": {"x": {"lte": 2}}}),
    _if("hub", {"vars": {"x": {"gte": 3}}}),
]
X_MOVES = {
    "rise": {"text": "r", "choices": [_go("hub", effect={"vars": {"x": {"inc": 1}}})]}
}


@pytest.mark.parametrize(
    ("way_in", "unmet"),
    [
        (_go("yard", effect={"vars": {"x": {"set": 2}}}), None),
        (_go("yard", effect={"vars": {"x": {"set": 5}}}), "it sets x to 5"),
        (_if("yard", {"vars": {"x": {"gte": 1, "lte": 3}}}), None),
        (_if("yard", {"vars": {"x": {"gte": 1}}}), "it can lead in when x is above 3"),
        (
            _if(
                "yard", {"vars": {"x": {"lte": 3}}}, effect={"vars": {"x": {"inc": 1}}}
            ),
            "it can lead in from x is 3, adding to x",
        ),
        (
            _if(
                "yard",
                {"vars": {"x": {"gte": 0, "lte": 2}}},
                effect={"vars": {"x": {"inc": 1}}},
            ),
            None,
        ),
        (
            _if(
                "yard",
                {"vars": {"x": {"gt": 0, "lt": 3}}},
                effect={"vars": {"x": {"set": 0, "inc": 2}}},
            ),
            None,
        ),
        (
            _if(
                "yard",
                {"vars": {"x": {"gte": 1, "lte": 3}}},
                effect={"flags": {"f": True}},
            ),
            None,
        ),
    ],
    ids=[
        "set-ok",
        "set-bad",
        "same-ok",
        "same-bad",
        "inc-bad",
        "inc-ok",
        "set-inc",
        "other-effect",
    ],
)
def test_a_var_assume_is_followed_through_the_effect(
    way_in: dict[str, Any], unmet: str | None
) -> None:
    story = _venue(VAR, ROUTER, way_in=way_in, extra=X_MOVES)
    story = _with_link(story, "rise")
    found = [
        f.message for f in static_findings(story) if f.code == "region-assume-unmet"
    ]
    if unmet is None:
        assert found == []
    else:
        assert len(found) == 1
        assert unmet in found[0], found[0]


def _with_link(story: Story, scene_id: str) -> Story:
    """``story`` with the hub also leading to ``scene_id`` (so it is reachable)."""
    hub = story.scenes["hub"]
    link = Scene.from_dict("hub", {"text": "h", "choices": [_go(scene_id)]}).choices
    scenes = {**story.scenes, "hub": Scene("hub", hub.text, hub.choices + link)}
    return Story(
        story.title, story.start, scenes, {}, initial=story.initial, check="regions"
    )


def test_a_fractional_step_is_followed_as_a_closed_interval() -> None:
    # `half` moves by 0.5 (not whole): from (1, 2) the hull is [1.5, 2.5].
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _if(
                    "yard",
                    {"vars": {"half": {"gt": 1, "lt": 2}}},
                    effect={"vars": {"half": {"inc": 0.5}}},
                ),
                _go("hub", effect={"vars": {"half": {"inc": 0.5}}}),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"vars": ["half"]},
                "assume": {"vars": {"half": {"gte": 1.5, "lte": 2.5}}},
            },
            "choices": [_if("hub", {"vars": {"half": {"gt": 0}}})],
        },
        "end": {"text": "e"},
    }
    assert _codes(_story(raw)) == []
    tight = json.loads(json.dumps(raw))
    tight["yard"]["region"]["assume"] = {"vars": {"half": {"gt": 1.5, "lte": 2.5}}}
    assert _codes(_story(tight)) == ["region-assume-unmet"]


def test_rounding_that_lands_a_threshold_inside_is_not_trusted() -> None:
    # (0.9 - 0.2) + 0.2 is 0.8999999999999999 in floats: the moved interval
    # straddles 0.9 where `ne 0.9` must hold throughout, so the check refuses
    # rather than guess (an over-report at worst, never a miss).
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _if(
                    "yard",
                    {"vars": {"v": {"gt": 0.9 - 0.2}}},
                    effect={"vars": {"v": {"inc": 0.2}, "w": {"set": 1}}},
                ),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"vars": ["v"]},
                "assume": {"vars": {"v": {"ne": 0.9}}},
            },
            "choices": [_if("hub", {"vars": {"v": {"gt": 0}}})],
        },
        "end": {"text": "e"},
    }
    assert "adding to v" in _only(_story(raw), "region-assume-unmet")


def test_a_shift_too_large_to_follow_is_not_trusted() -> None:
    # Content numbers stay below 2**52, but a threshold less a shift can
    # still pass it: 4e15 below -4e15 is -8e15, past where the check trusts
    # interval arithmetic.
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard", effect={"vars": {"x": {"inc": 4e15}}}),
                _go("hub", effect={"vars": {"x": {"inc": -1}}}),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"vars": ["x"]},
                "assume": {"vars": {"x": {"gte": -4e15}}},
            },
            "choices": [_if("hub", {"vars": {"x": {"gte": -4e15}}})],
        },
        "end": {"text": "e"},
    }
    message = _only(_story(raw), "region-assume-unmet")
    assert "it changes x by amounts too large to follow exactly" in message


def test_a_way_in_reading_too_much_is_not_trusted() -> None:
    keys = [f"k{i}" for i in range(17)]
    raised = {
        "raise": {
            "text": "r",
            "choices": [_go("hub", effect={"flags": dict.fromkeys(keys, True)})],
        }
    }
    story = _venue(SHUT, READ_F, way_in=_if("yard", {"all": keys}), extra=raised)
    assert "it reads too many keys to check" in _only(story, "region-assume-unmet")


def test_starting_in_a_region_must_satisfy_its_assume() -> None:
    raw = {
        "yard": {
            "text": "y",
            "region": {"reads": {"flags": ["f"]}, "assume": {"all": ["f"]}},
            "choices": [_if("end", {"all": ["f"]})],
        },
        "end": {"text": "e"},
    }
    assert "the story starts in region 'yard'" in _only(
        _story(raw, start="yard"), "region-assume-unmet"
    )
    assert _codes(_story(raw, start="yard", initial={"flags": ["f"]})) == []


# --------------------------------------------------------------------------- #
# Arrival states
# --------------------------------------------------------------------------- #


def _arrivals(story: Story) -> list[str]:
    [statics] = region_statics(story)
    return [a.describe(statics.live.bits) for a in statics.arrivals(story)]


def test_a_rising_var_arrives_as_each_value_then_saturated() -> None:
    # x rises by 1 inside, from 0 (its only start); gte 3 is the top gate.
    story = _venue(
        {"reads": {"vars": ["x"]}},
        [
            _if("hub", {"vars": {"x": {"lt": 3}}}, effect={"vars": {"x": {"inc": 1}}}),
            _if("hub", {"vars": {"x": {"gte": 3}}}),
            _go("hub", effect={"vars": {"x": {"set": 0}}}),
        ],
    )
    assert _arrivals(story) == ["x is 0", "x is 1", "x is 2", "x is 3 or more"]
    [statics] = region_statics(story)
    assert not statics.proof_void
    first = next(iter(statics.arrivals(story)))
    assert first.state(statics.live.bits) == (("var x", "0"),)


def test_a_gt_top_keeps_its_threshold_apart() -> None:
    story = _venue(
        {"reads": {"vars": ["x"]}},
        [_if("hub", {"vars": {"x": {"gt": 1}}}, effect={"vars": {"x": {"inc": 1}}})],
    )
    assert _arrivals(story) == ["x is 0", "x is 1", "x is above 1"]


def test_a_falling_var_needs_an_upper_bound() -> None:
    falls = [
        _if("hub", {"vars": {"x": {"gte": 1}}}, effect={"vars": {"x": {"inc": -1}}})
    ]
    raised = {
        "rise": {
            "text": "r",
            "choices": [_go("hub", effect={"vars": {"x": {"inc": 1}}})],
        }
    }
    story = _with_link(_venue({"reads": {"vars": ["x"]}}, falls, extra=raised), "rise")
    assert _only(story, "region-var-unbounded") == (
        "region 'yard' changes var 'x' inside, and nothing bounds it above on "
        "arrival, so its arrival values cannot be listed. Bound it in the "
        'region\'s "assume" (e.g. add "vars": {"x": {"lte": 0}}); every way in '
        "must then guarantee it."
    )
    bounded = {"reads": {"vars": ["x"]}, "assume": {"vars": {"x": {"lte": 2}}}}
    way_in = _if("yard", {"vars": {"x": {"lte": 2}}})
    story = _with_link(_venue(bounded, falls, way_in=way_in, extra=raised), "rise")
    assert static_findings(story) == []
    # `gte 1` tells 1 from below it, so the floor class is "below 1".
    assert _arrivals(story) == ["x is below 1", "x is 1", "x is 2"]


def test_a_var_moving_both_ways_needs_both_bounds() -> None:
    both = [
        _if("hub", {"vars": {"x": {"gte": 1}}}, effect={"vars": {"x": {"inc": -1}}}),
        _go("hub", effect={"vars": {"x": {"inc": 1}}}),
    ]
    assert "nothing bounds it below" in _only(
        _venue({"reads": {"vars": ["x"]}}, both), "region-var-unbounded"
    )
    lower = {"reads": {"vars": ["x"]}, "assume": {"vars": {"x": {"gte": 0}}}}
    assert "nothing bounds it above" in _only(
        _venue(lower, both), "region-var-unbounded"
    )
    boxed = {"reads": {"vars": ["x"]}, "assume": {"vars": {"x": {"gte": 0, "lte": 2}}}}
    way_in = _if("yard", {"vars": {"x": {"gte": 0, "lte": 2}}})
    story = _venue(boxed, both, way_in=way_in)
    assert _arrivals(story) == ["x is 0", "x is 1", "x is 2"]


def test_a_rising_var_needs_a_lower_bound() -> None:
    rises = [
        _if("hub", {"vars": {"x": {"gte": 1}}}, effect={"vars": {"x": {"inc": 1}}})
    ]
    drops = {
        "drop": {
            "text": "d",
            "choices": [_go("hub", effect={"vars": {"x": {"inc": -1}}})],
        }
    }
    story = _with_link(_venue({"reads": {"vars": ["x"]}}, rises, extra=drops), "drop")
    assert "nothing bounds it below" in _only(story, "region-var-unbounded")


def test_a_var_changed_inside_must_be_whole() -> None:
    half = [
        _if("hub", {"vars": {"f": {"gte": 1}}}, effect={"vars": {"f": {"inc": 0.5}}})
    ]
    assert "'f' is not always a whole number" in _only(
        _venue({"reads": {"vars": ["f"]}}, half), "region-var-unbounded"
    )


def test_a_var_nothing_inside_changes_arrives_once_per_cell() -> None:
    # The return register: callers set it, the rite routes back on eq.
    calls = {
        "c1": {
            "text": "c",
            "choices": [_go("hub", effect={"vars": {"r": {"set": 1}}})],
        },
        "c2": {
            "text": "c",
            "choices": [_go("hub", effect={"vars": {"r": {"set": 2}}})],
        },
    }
    back = [
        _if("hub", {"vars": {"r": {"eq": 1}}}),
        _if("hub", {"vars": {"r": {"eq": 2}}}),
    ]
    story = _with_link(
        _with_link(_venue({"reads": {"vars": ["r"]}}, back, extra=calls), "c1"), "c2"
    )
    assert _arrivals(story) == ["r is 0", "r is 1", "r is 2"]
    # A var no inc touches but a fraction can reach: one value per cell.
    half = {
        "h": {
            "text": "h",
            "choices": [_go("hub", effect={"vars": {"q": {"set": 0.5}}})],
        }
    }
    q = [_if("hub", {"vars": {"q": {"gt": 0}}})]
    story = _with_link(_venue({"reads": {"vars": ["q"]}}, q, extra=half), "h")
    assert _arrivals(story) == ["q is 0", "q is 0.5"]
    # A var raised outside but only read inside: one value per class.
    up = {
        "up": {"text": "u", "choices": [_go("hub", effect={"vars": {"x": {"inc": 1}}})]}
    }
    x = [
        _if("hub", {"vars": {"x": {"gte": 2}}}),
        _if("hub", {"vars": {"x": {"eq": 2}}}),
    ]
    story = _with_link(_venue({"reads": {"vars": ["x"]}}, x, extra=up), "up")
    assert _arrivals(story) == [
        "x is below 2 (e.g. 0)",
        "x is 2",
        "x is above 2 (e.g. 3)",
    ]


def test_grouped_and_assumed_bits_shrink_the_arrivals() -> None:
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _if("yard", {"none": ["c"]}),
                _go("hub", effect={"flags": {"a": True, "b": False, "c": False}}),
                _go("hub", effect={"flags": {"b": True, "a": False, "c": False}}),
                _go("hub", effect={"flags": {"c": True, "a": False, "b": False}}),
                _go("hub", effect={"flags": {"d": True}}),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"flags": ["a", "b", "c", "d"]},
                "assume": {"none": ["c"], "any": ["a", "d"]},
            },
            "choices": [_if("hub", {"any": ["a", "b", "c", "d"]})],
        },
        "end": {"text": "e"},
    }
    story = _story(raw, groups={"g": {"flags": ["a", "b", "c"]}})
    [statics] = region_statics(story)
    # (none, a, b) x (d, not d) with c unset, and "a or d" holding: four.
    assert statics.starts == 4
    assert _arrivals(story) == [
        "'a' is unset, 'b' is unset, 'c' is unset and 'd' is set",
        "'a' is set, 'b' is unset, 'c' is unset and 'd' is unset",
        "'a' is set, 'b' is unset, 'c' is unset and 'd' is set",
        "'a' is unset, 'b' is set, 'c' is unset and 'd' is set",
    ]


def test_a_region_reading_too_much_is_too_wide() -> None:
    flags = [f"k{i}" for i in range(17)]
    wide = {"reads": {"flags": flags}}
    raised = {
        "raise": {
            "text": "r",
            "choices": [_go("hub", effect={"flags": dict.fromkeys(flags, True)})],
        }
    }
    story = _venue(wide, [_if("hub", {"any": flags})], extra=raised)
    message = _only(story, "region-too-wide")
    assert message.startswith(f"region 'yard' would be checked from {2**17} arrival")
    assert REGION_STARTS_CAP < 2**17


def test_a_var_with_too_many_values_is_too_wide() -> None:
    region = {
        "reads": {"vars": ["x"]},
        "assume": {"vars": {"x": {"gte": 0, "lte": 99_999}}},
    }
    both = [
        _if("hub", {"vars": {"x": {"gte": 1}}}, effect={"vars": {"x": {"inc": -1}}}),
        _go("hub", effect={"vars": {"x": {"inc": 1}}}),
    ]
    way_in = _if("yard", {"vars": {"x": {"gte": 0, "lte": 99_999}}})
    story = _venue(region, both, way_in=way_in)
    assert "would be checked from 100000 arrival states" in _only(
        story, "region-too-wide"
    )


def test_a_region_nothing_leads_into_is_checked_from_the_start_or_not_at_all() -> None:
    raw = {
        "yard": {
            "text": "y",
            "region": {"reads": {"vars": ["x"]}},
            "choices": [_if("end", {"vars": {"x": {"gte": 1}}})],
        },
        "end": {"text": "e"},
    }
    story = _story(raw, start="yard", initial={"vars": {"x": 2}})
    [statics] = region_statics(story)
    assert (statics.entered, statics.starts) == (False, 1)
    assert _arrivals(story) == ["x is 2"]
    island = _story({**raw, "hub": {"text": "h", "choices": [_go("end")]}}, start="hub")
    [statics] = region_statics(island)
    assert (statics.entered, statics.starts) == (False, 0)
    assert list(statics.arrivals(island)) == []


def test_region_statics_runs_only_in_regions_mode() -> None:
    story = _venue({}, [_if("hub", {"all": ["f"]})])
    assert "region-undeclared-read" in [f.code for f in lint_story(story)]
    whole = Story(story.title, story.start, story.scenes, {}, check="whole")
    assert static_findings(whole) == []
    assert region_statics(story, only=["nope"]) == []
    assert [s.entry for s in region_statics(story, only=["yard"])] == ["yard"]


def test_validate_says_how_many_scenes_wait_on_regions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"flags": ["f"]}},
            "choices": [_if("hub", {"all": ["f"]})],
        },
        "end": {"text": "e"},
    }
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(raw), encoding="utf-8")
    meta = {"title": "T", "start": "hub", "check": "regions"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert main(["--story", str(tmp_path), "--validate"]) == 0
    out = capsys.readouterr().out
    assert (
        "region checks (run --check) must prove 1 scene not total on their own." in out
    )
    assert main(["--story", str(tmp_path), "--validate", "--check-mode", "whole"]) == 0
    assert "region checks" not in capsys.readouterr().out


def test_infinity_is_the_saturated_value() -> None:
    story = _venue(
        {"reads": {"vars": ["x"]}},
        [_if("hub", {"vars": {"x": {"gte": 1}}}, effect={"vars": {"x": {"inc": 1}}})],
    )
    [statics] = region_statics(story)
    assert [a.values["x"] for a in statics.arrivals(story)] == [0, math.inf]


def test_write_scene_answers_with_the_reads_to_paste(tmp_path: Path) -> None:
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _go("end"),
                _go("hub", effect={"flags": {"f": True}}),
            ],
        },
        "end": {"text": "e"},
    }
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(raw), encoding="utf-8")
    meta = {"title": "T", "start": "hub", "check": "regions"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    result = tools.write_scene(
        str(tmp_path),
        "yard",
        "y",
        choices=[{"label": "back", "goto": "hub", "if": {"all": ["f"]}}],
        region={"exits": ["hub"]},
    )
    [problem] = result["problems"]
    assert problem["code"] == "region-undeclared-read"
    assert problem["message"].endswith('Set its "reads" to {"flags": ["f"]}.')
    assert "paste the 'reads' value" in problem["fix"]
