"""Region walks prove a region cannot strand the player.

Several named fixtures each strand the player only from one kind of
arrival state, so an arrival enumeration that drops that kind misses the
soft-lock; each is checked against the whole walk, which finds it too.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmarks.regiongen import engine_walk
from nanorpg.cli import main
from nanorpg.engine.analysis import (
    DEFAULT_CHECKS,
    analyze_story,
    format_report,
    walk_states,
)
from nanorpg.engine.analysis.region_walk import check_regions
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


def _whole_softlocks(story: Story) -> set[str]:
    walk = walk_states(replace(story, check="whole"))
    assert not walk.truncated
    return {s for s in walk.dead_ends if story.scenes[s].choices}


def _region_softlocks(story: Story) -> set[str]:
    _results, _statics, walked = check_regions(story)
    return {f.scene for f in walked if f.code == "region-softlock" and f.scene}


def _yard(
    region: dict[str, Any], *inside: dict[str, Any], **more: Any
) -> dict[str, Any]:
    return {
        "text": "y",
        "region": {"exits": ["hub"], **region},
        "choices": list(inside),
        **more,
    }


# --------------------------------------------------------------------------- #
# Named counterexamples: each kind of arrival key, enumerated
# --------------------------------------------------------------------------- #

#: R1: the only gate is a count over a flag set before arrival.
R1 = {
    "hub": {
        "text": "h",
        "choices": [_go("yard"), _go("hub", effect={"flags": {"f": True}}), _go("end")],
    },
    "yard": _yard(
        {"reads": {"flags": ["f"]}}, _if("hub", {"count": {"flags": ["f"], "lte": 0}})
    ),
    "end": {"text": "e"},
}
#: R2: the entry increments x before the gate reads it.
R2 = {
    "hub": {
        "text": "h",
        "choices": [
            _go("yard"),
            _go("hub", effect={"vars": {"x": {"inc": 1}}}),
            _go("end"),
        ],
    },
    "yard": _yard(
        {"reads": {"vars": ["x"]}}, _go("mid", effect={"vars": {"x": {"inc": 1}}})
    ),
    "mid": {"text": "m", "choices": [_if("hub", {"vars": {"x": {"lte": 2}}})]},
    "end": {"text": "e"},
}
#: R3: the region's one-time way out is gone on the second visit.
R3 = {
    "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
    "yard": _yard(
        {"reads": {"flags": ["f"]}},
        _go("hub", once=True),
        _if("hub", {"all": ["f"]}),
    ),
    "end": {"text": "e", "choices": []},
    "never": {"text": "n", "choices": [_go("hub", effect={"flags": {"f": True}})]},
}
#: R4: arriving with x = 2 exactly is the one that strands (x + 1 == 3).
R4 = {
    "hub": {
        "text": "h",
        "choices": [
            _go("yard"),
            _go("hub", effect={"vars": {"x": {"inc": 1}}}),
            _go("end"),
        ],
    },
    "yard": _yard(
        {"reads": {"vars": ["x"]}}, _go("mid", effect={"vars": {"x": {"inc": 1}}})
    ),
    "mid": {"text": "m", "choices": [_if("hub", {"vars": {"x": {"ne": 3}}})]},
    "end": {"text": "e"},
}
#: R8: the region reads two of three exactly-one titles; holding the third strands.
R8 = {
    "hub": {
        "text": "h",
        "choices": [
            _go("yard"),
            _go("hub", effect={"flags": {"b": True, "a": False, "c": False}}),
            _go("hub", effect={"flags": {"c": True, "a": False, "b": False}}),
            _go("end"),
        ],
    },
    "yard": _yard(
        {"reads": {"flags": ["a", "b"]}},
        _if("hub", {"all": ["a"]}),
        _if("hub", {"all": ["b"]}),
    ),
    "end": {"text": "e"},
}


@pytest.mark.parametrize(
    ("raw", "stranded", "options"),
    [
        (R1, "yard", {}),
        (R2, "mid", {}),
        (R3, "yard", {}),
        (R4, "mid", {}),
        (
            R8,
            "yard",
            {
                "groups": {"title": {"flags": ["a", "b", "c"], "exactly_one": True}},
                "initial": {"flags": ["a"]},
            },
        ),
    ],
    ids=["R1-count", "R2-inc", "R3-once", "R4-rising", "R8-exactly-one"],
)
def test_each_kind_of_arrival_key_is_enumerated(
    raw: dict[str, Any], stranded: str, options: dict[str, Any]
) -> None:
    story = _story(raw, **options)
    assert stranded in _whole_softlocks(story)
    assert stranded in _region_softlocks(story)
    results, statics, _walked = check_regions(story)
    assert statics == ()
    assert all(r.proven for r in results)


def test_a_clean_region_is_proven_with_no_findings() -> None:
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
        "yard": _yard({}, _go("hub")),
        "end": {"text": "e"},
    }
    report = analyze_story(_story(raw))
    assert report.findings == ()
    [result] = report.regions
    assert (result.id, result.proven, result.starts) == ("yard", True, 1)
    assert result.members == {"yard"}


# --------------------------------------------------------------------------- #
# What a walk reports
# --------------------------------------------------------------------------- #

VENUE = {
    "hub": {
        "text": "h",
        "choices": [
            _if("yard", {"none": ["shut"]}),
            _go("hub", effect={"vars": {"bond": {"inc": 1}}}),
            _go("end"),
        ],
    },
    "yard": _yard(
        {"reads": {"vars": ["bond"], "flags": ["shut"]}, "assume": {"none": ["shut"]}},
        _if("b0", {"vars": {"bond": {"eq": 0}}}),
        _if("b1", {"vars": {"bond": {"eq": 1}}}),
        _if("b2", {"vars": {"bond": {"gte": 3}}}),
    ),
    "b0": {"text": "", "choices": [_go("hub", effect={"vars": {"bond": {"inc": 1}}})]},
    "b1": {"text": "", "choices": [_go("hub", effect={"flags": {"shut": True}})]},
    "b2": {"text": "", "choices": [_if("hub", {"all": ["shut"]})]},
    "end": {"text": "e"},
}


def test_a_soft_lock_names_its_arrival_and_route() -> None:
    story = _story(VENUE)
    _results, _statics, walked = check_regions(story)
    locks = [f for f in walked if f.code == "region-softlock"]
    assert [(f.scene, f.route, f.state) for f in locks] == [
        ("b2", (2,), (("flag shut", "unset"), ("var bond", "3 or more"))),
        ("yard", (), (("flag shut", "unset"), ("var bond", "2"))),
    ]
    assert locks[0].message == (
        "region 'yard': arriving when 'shut' is unset and bond is 3 or more, "
        "choices [2] lead to 'b2', where nothing is offered. This arrival state "
        "may not be reachable in play; if it is not, rule it out: tighten the "
        'region\'s "assume" (the scenes that lead here must then guarantee it), '
        "or declare a group."
    )
    assert "nothing is offered at 'yard' itself." in locks[1].message
    assert _region_softlocks(story) == _whole_softlocks(story)


def test_what_no_arrival_reaches_is_dead() -> None:
    story = _story(VENUE)
    _results, _statics, walked = check_regions(story)
    dead = [(f.code, f.scene, f.choice) for f in walked if f.code != "region-softlock"]
    assert dead == [("dead-choice", "b2", 0)]
    message = next(f.message for f in walked if f.code == "dead-choice")
    assert message.endswith("-- no arrival at region 'yard' offers it")
    whole = walk_states(replace(story, check="whole"))
    assert ("b2", 0) not in whole.selectable


def test_a_scene_no_arrival_reaches_is_a_ghost() -> None:
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
        "yard": _yard({}, _go("hub"), _if("cave", {"all": ["never"]})),
        "cave": {"text": "c", "choices": [_go("hub")]},
        "end": {"text": "e"},
    }
    _results, _statics, walked = check_regions(_story(raw))
    # `never` is set by nothing, so it is unset on every arrival.
    assert [(f.code, f.scene) for f in walked] == [
        ("ghost-scene", "cave"),
        ("dead-choice", "yard"),
    ]
    assert walked[0].message.endswith("-- no arrival at region 'yard' reaches it")


def test_nested_regions_report_a_dead_choice_once() -> None:
    raw = {
        "hub": {"text": "h", "choices": [_go("outer"), _go("end")]},
        "outer": {
            "text": "o",
            "region": {"exits": ["hub"]},
            "choices": [_go("inner"), _go("hub")],
        },
        "inner": {
            "text": "i",
            "region": {"exits": ["outer"]},
            "choices": [_go("outer"), _if("outer", {"all": ["never"]})],
        },
        "end": {"text": "e"},
    }
    _results, _statics, walked = check_regions(_story(raw))
    assert [(f.code, f.scene, f.choice) for f in walked] == [
        ("dead-choice", "inner", 1)
    ]


def test_nested_regions_report_a_ghost_once() -> None:
    raw = {
        "hub": {"text": "h", "choices": [_go("outer"), _go("end")]},
        "outer": {
            "text": "o",
            "region": {"exits": ["hub"]},
            "choices": [_go("inner"), _go("hub")],
        },
        "inner": {
            "text": "i",
            "region": {"exits": ["outer"]},
            "choices": [_go("outer"), _if("cave", {"all": ["never"]})],
        },
        "cave": {"text": "c", "choices": [_go("inner")]},
        "end": {"text": "e"},
    }
    _results, _statics, walked = check_regions(_story(raw))
    assert [(f.code, f.scene) for f in walked] == [
        ("ghost-scene", "cave"),
        ("dead-choice", "inner"),
    ]


def test_a_region_nothing_can_enter_has_nothing_alive() -> None:
    # Its assume needs both of a group's members: no state allows it, and
    # the one way in (which asks for both too) can never be taken.
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _if("yard", {"all": ["a", "b"]}),
                _go("hub", effect={"flags": {"a": True, "b": False}}),
                _go("hub", effect={"flags": {"b": True, "a": False}}),
                _go("end"),
            ],
        },
        "yard": _yard(
            {"reads": {"flags": ["a", "b"]}, "assume": {"all": ["a", "b"]}},
            _if("hub", {"all": ["a", "b"]}),
        ),
        "end": {"text": "e"},
    }
    groups = {"g": {"flags": ["a", "b"]}}
    results, statics, walked = check_regions(_story(raw, groups=groups))
    assert statics == ()
    assert [(r.starts, r.proven) for r in results] == [(0, True)]
    assert [(f.code, f.scene) for f in walked] == [("ghost-scene", "yard")]


def test_a_region_that_cannot_be_proved_is_not_walked() -> None:
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _go("end"),
                _go("hub", effect={"flags": {"f": True}}),
            ],
        },
        "yard": _yard({}, _if("hub", {"all": ["f"]})),
        "end": {"text": "e"},
    }
    results, statics, walked = check_regions(_story(raw))
    assert [f.code for f in statics] == ["region-undeclared-read"]
    assert walked == ()
    assert [(r.proven, r.states) for r in results] == [(False, 0)]


def test_a_walk_over_budget_is_truncated_and_unproven() -> None:
    story = _story(VENUE)
    report = analyze_story(story, max_states=2)
    assert report.truncated
    assert [r.proven for r in report.regions] == [False]
    assert "region-truncated" in [f.code for f in report.findings]
    assert "regions: 0 proven, 1 unproven (yard)" in format_report(report)


def test_the_start_region_is_walked_from_the_start_alone() -> None:
    # One region around the whole story: the identity property of 10.2.
    raw = {
        "hub": {
            "text": "h",
            "region": {"reads": {"flags": ["f"]}},
            "choices": [
                _go("hub", once=True, effect={"flags": {"f": True}}),
                _if("end", {"all": ["f"]}),
                _go("trap", effect={"items": {"add": ["key"]}}),
            ],
        },
        "trap": {
            "text": "t",
            "choices": [_if("hub", {"items": ["key"], "none": ["f"]})],
        },
        "end": {"text": "e"},
    }
    story = _story(raw)
    [result] = check_regions(story)[0]
    assert result.starts == 1
    assert _region_softlocks(story) == _whole_softlocks(story) == {"trap"}


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #


def test_the_report_text() -> None:
    report = analyze_story(_story(VENUE))
    assert report.mode == "regions"
    text = format_report(report)
    assert text.splitlines()[:7] == [
        "mode: regions  |  scenes total on their own: 3  |  regions: 1  |  "
        f"states explored: {report.states_explored}",
        "left to region checks: 2 scenes  |  not total: 0",
        "regions: 1 proven",
        "  widest: yard (4 arrival states, 4 scenes, 8 states)",
        "reachability: 6/6 scenes and 8/9 choices confirmed, 1 dead, 0 unconfirmed",
        "endings confirmed: 1",
        "endings: end",
    ]
    assert "  warning: region 'yard': arriving when" in text
    clean = _story(
        {
            "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
            "yard": _yard({}, _go("hub")),
            "end": {"text": "e"},
        }
    )
    assert format_report(analyze_story(clean)).endswith("no structural problems found.")


def test_a_wide_region_is_noted() -> None:
    flags = [f"k{i:02}" for i in range(13)]
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _go("end"),
                _go("hub", effect={"flags": dict.fromkeys(flags, True)}),
            ],
        },
        "yard": _yard(
            {"reads": {"flags": flags}}, _go("hub"), _if("hub", {"any": flags})
        ),
        "end": {"text": "e"},
    }
    text = format_report(analyze_story(_story(raw)))
    assert "  widest: yard (8192 arrival states, 1 scene, 8193 states) -- wide" in text


def test_a_story_with_no_region_reports_none() -> None:
    raw = {"hub": {"text": "h", "choices": [_go("end")]}, "end": {"text": "e"}}
    report = analyze_story(_story(raw))
    assert report.regions == ()
    assert format_report(report).splitlines()[2] == "regions: 0 proven"


def test_the_static_findings_come_once_and_only_when_asked() -> None:
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _go("end"),
                _go("hub", effect={"flags": {"f": True}}),
            ],
        },
        "yard": _yard({}, _if("hub", {"all": ["f"]})),
        "end": {"text": "e"},
    }
    story = _story(raw)
    codes = [f.code for f in analyze_story(story).findings]
    assert codes.count("region-undeclared-read") == 1
    walk_only = [c for c in DEFAULT_CHECKS if c.name == "softlock"]
    assert analyze_story(story, checks=walk_only).findings == ()


def test_a_focused_run_shows_the_region(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(VENUE), encoding="utf-8")
    meta = {"title": "T", "start": "hub"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    # A whole-mode story: --region implies regions mode.
    assert main(["--story", str(tmp_path), "--check", "--region", "yard"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [
        "region yard: proven  |  4 arrival states  |  4 scenes  |  8 states",
        "  reads: flag shut, var bond  |  exits: hub",
    ]
    assert main(["--story", str(tmp_path), "--check", "--region", "cave"]) == 2
    assert "no region is declared on cave (regions: yard)" in capsys.readouterr().err


def test_a_focused_run_shows_a_region_with_no_reads_or_exits() -> None:
    raw = {
        "hub": {"text": "h", "region": {}, "choices": [_go("end")]},
        "end": {"text": "e"},
    }
    report = analyze_story(_story(raw), regions=["hub"])
    assert format_report(report).splitlines()[1] == (
        "  reads: nothing  |  exits: none (runs to its endings)"
    )
    broken = replace(
        _story(raw),
        scenes={
            **_story(raw).scenes,
            "hub": Scene.from_dict(
                "hub",
                {
                    "text": "h",
                    "region": {},
                    "choices": [
                        _if("end", {"all": ["f"]}),
                        _go("end", effect={"flags": {"f": True}}),
                    ],
                },
            ),
        },
    )
    assert format_report(analyze_story(broken, regions=["hub"])).startswith(
        "region hub: NOT proven"
    )


def test_unknown_regions_on_a_story_without_any(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    raw = {"hub": {"text": "h"}}
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(raw), encoding="utf-8")
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "T", "start": "hub"}), encoding="utf-8"
    )
    assert main(["--story", str(tmp_path), "--check", "--region", "x"]) == 2
    assert "(regions: none)" in capsys.readouterr().err


def test_the_mcp_full_check_runs_regions(tmp_path: Path) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(json.dumps(VENUE), encoding="utf-8")
    meta = {"title": "T", "start": "hub", "check": "regions"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    result = tools.check_story(str(tmp_path), depth="full")
    codes = [p["code"] for p in result["problems"]]
    assert codes.count("region-softlock") == 2
    assert all(p["fix"] for p in result["problems"])


# --------------------------------------------------------------------------- #
# R9: an `assume` may name what the region does not read on arrival
# --------------------------------------------------------------------------- #


def _assuming(gate: dict[str, Any], *setters: dict[str, Any]) -> dict[str, Any]:
    return {
        "hub": {"text": "h", "choices": [*setters, _if("yard", gate), _go("end")]},
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"flags": ["a"]}, "assume": gate},
            "choices": [_if("hub", {"all": ["a"]})],
        },
        "end": {"text": "e"},
    }


def _sets(flag: str) -> dict[str, Any]:
    return _go("hub", effect={"flags": {flag: True}})


R9 = {
    "R9a-any": _assuming({"any": ["a", "b"]}, _sets("a"), _sets("b")),
    "R9b-all": _assuming({"all": ["ticket"]}, _sets("a"), _sets("ticket")),
    "R9c-items": _assuming(
        {"items": ["coin"]}, _sets("a"), _go("hub", effect={"items": {"add": ["coin"]}})
    ),
    "R9d-count": _assuming(
        {"count": {"flags": ["a", "b"], "gte": 1}}, _sets("a"), _sets("b")
    ),
}


@pytest.mark.parametrize("name", sorted(R9))
def test_assume_may_name_what_the_region_does_not_read(name: str) -> None:
    # The unread bit is not part of an arrival, but it is not "unset" either:
    # an arrival is allowed when some value of it satisfies the assume.
    story = _story(R9[name])
    engine = engine_walk(story)
    assert engine is not None
    assert engine[0] == _whole_softlocks(story) == {"yard"}
    results, statics, walked = check_regions(story)
    assert statics == ()
    assert {f.scene for f in walked if f.code == "region-softlock"} == {"yard"}
    assert not [f for f in walked if f.code in ("ghost-scene", "dead-choice")]
    assert results[0].starts == 2  # `a` unset, `a` set


def test_an_ending_a_region_never_reaches_is_not_dead_by_region() -> None:
    # The region's own way to `salt` needs a flag nothing inside sets, so no
    # arrival reaches it there; the hub reaches it directly. Were the ending a
    # member, the region's walk would call it a ghost scene -- a false proof.
    story = _story(
        {
            "hub": {"text": "h", "choices": [_go("yard"), _go("salt")]},
            "yard": {
                "text": "y",
                "region": {"exits": ["hub"]},
                "choices": [_if("salt", {"all": ["never"]}), _go("hub")],
            },
            "salt": {"text": "the salt sea"},
        }
    )
    results, statics, walked = check_regions(story)
    assert statics == ()
    assert [r.proven for r in results] == [True]
    assert [(f.code, f.scene, f.choice) for f in walked] == [("dead-choice", "yard", 0)]
    report = analyze_story(story)
    assert "salt" in report.reachable_scenes
    assert not [f for f in report.findings if f.scene == "salt"]


def test_a_region_leading_to_an_ending_is_walked_to_it() -> None:
    # The ending is a way out of the walk, like an exit: reaching it is no
    # soft-lock, and an arrival that can only end there is still proven.
    story = _story(
        {
            "hub": {
                "text": "h",
                "choices": [
                    _go("yard"),
                    _go("salt"),
                    _go("hub", effect={"flags": {"f": True}}),
                ],
            },
            "yard": {
                "text": "y",
                "region": {"exits": ["hub"], "reads": {"flags": ["f"]}},
                "choices": [_if("hub", {"all": ["f"]}), _go("salt")],
            },
            "salt": {"text": "the salt sea"},
        }
    )
    results, statics, walked = check_regions(story)
    assert (statics, walked) == ((), ())
    assert [(r.proven, r.starts) for r in results] == [(True, 2)]


def test_a_region_declared_on_an_ending_is_no_softlock() -> None:
    # The one way an ending is a member: as the region's own entry.
    story = _story(
        {
            "hub": {"text": "h", "choices": [_go("salt")]},
            "salt": {"text": "the salt sea", "region": {}},
        }
    )
    results, statics, walked = check_regions(story)
    assert (statics, walked) == ((), ())
    assert [r.proven for r in results] == [True]
