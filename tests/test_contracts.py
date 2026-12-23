"""Region summaries against stub contracts: ``--against`` and rows."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from nanorpg.cli import main
from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.analysis.contracts import (
    Outcome,
    _compose,
    as_contract,
    compare_contracts,
    row_of,
    rows,
    summarize,
    summary_keys,
)
from nanorpg.engine.analysis.domains import FLAG, ITEM
from nanorpg.engine.analysis.region_walk import check_regions
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import merge_stories
from nanorpg.engine.models import (
    AddonSpec,
    ContentError,
    Effect,
    InitialState,
    Region,
    Scene,
    Story,
    VarOp,
    parse_terms,
)
from nanorpg.engine.state import GameState, apply_effect

VAR = "var"


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(raw: dict[str, Any], **meta: Any) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story("T", "hub", scenes, {}, check="regions", **meta)


REGION = {"exits": ["hub"], "reads": {"vars": ["bond"]}}

#: The hub reads `debt` and `court`, so they are what a venture's summary keeps.
HUB = {
    "text": "h",
    "choices": [
        _go("yard"),
        _go("hub", effect={"vars": {"bond": {"inc": 1}}}),
        _if("end", {"all": ["debt"]}),
        _if("end", {"vars": {"court": {"gte": 2}}}),
        _go("end"),
    ],
}

#: A finished venture: it routes on the bond, and each beat has its outcome.
VENTURE = {
    "hub": HUB,
    "yard": {
        "text": "y",
        "region": REGION,
        "choices": [
            _if("cold", {"vars": {"bond": {"eq": 0}}}),
            _if("warm", {"vars": {"bond": {"gte": 1}}}),
        ],
    },
    "cold": {
        "text": "c",
        "choices": [_go("hub", effect={"vars": {"court": {"inc": 1}}})],
    },
    "warm": {
        "text": "w",
        "choices": [
            _go("spar", effect={"flags": {"debt": True}}),
            _go("hub", effect={"vars": {"court": {"inc": 1}}}),
        ],
    },
    "spar": {
        "text": "s",
        "choices": [_go("hub", effect={"vars": {"court": {"inc": 1}}})],
    },
    "end": {"text": "e"},
}

#: Its stub: one choice per planned outcome.
STUB = {
    "hub": HUB,
    "yard": {
        "text": "stub",
        "region": REGION,
        "choices": [
            _if(
                "hub",
                {"vars": {"bond": {"eq": 0}}},
                effect={"vars": {"court": {"inc": 1}}},
            ),
            _if(
                "hub",
                {"vars": {"bond": {"gte": 1}}},
                effect={"vars": {"court": {"inc": 1}}},
            ),
            _if(
                "hub",
                {"vars": {"bond": {"gte": 1}}},
                effect={"flags": {"debt": True}, "vars": {"court": {"inc": 1}}},
            ),
        ],
    },
    "end": {"text": "e"},
}


def _codes(story: Story, skeleton: Story) -> list[str]:
    return [f.code for f in compare_contracts(story, skeleton)]


# --------------------------------------------------------------------------- #
# Net effects and summaries
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("ops", "net"),
    [
        ([("inc", 1), ("inc", 2)], ("inc", 3)),
        ([("set", 4), ("inc", 1)], ("set", 5)),
        ([("inc", 1), ("set", 4)], ("set", 4)),
        ([("set", 4), ("set", 2)], ("set", 2)),
    ],
)
def test_var_writes_compose(
    ops: list[tuple[str, float]], net: tuple[str, float]
) -> None:
    keys = frozenset({(VAR, "x")})
    found: dict[Any, Any] = {}
    for op, value in ops:
        found = _compose(found, Effect(var_ops=(VarOp("x", op, value),)), keys)
    assert found == {(VAR, "x"): net}


def test_flag_and_item_writes_compose() -> None:
    keys = frozenset({(FLAG, "f"), (ITEM, "i"), (FLAG, "g")})
    effect = Effect(
        set_flags=(("f", True), ("f", False), ("ignored", True)),
        add_items=("i", "other"),
        remove_items=("i", "other"),
        var_ops=(VarOp("untracked", "inc", 1),),
    )
    assert _compose({(FLAG, "g"): True}, effect, keys) == {
        (FLAG, "f"): False,
        (ITEM, "i"): False,
        (FLAG, "g"): True,
    }
    assert _compose({}, None, keys) == {}


@pytest.mark.parametrize("seed", range(40))
def test_a_straight_line_sums_to_its_effects(seed: int) -> None:
    # 10.2: for a region that is a straight line, the summary's net effect is
    # apply_effect folded along the line.
    rng = random.Random(seed)
    names = ["a", "b"]
    effects = [
        Effect(
            set_flags=tuple((rng.choice(names), rng.random() < 0.5) for _ in range(2)),
            var_ops=tuple(
                VarOp("x", rng.choice(("inc", "set")), rng.randint(-2, 3))
                for _ in range(rng.randint(0, 2))
            ),
        )
        for _ in range(rng.randint(1, 5))
    ]
    raw: dict[str, Any] = {
        "hub": {"text": "h", "choices": [_go("s0"), _go("end")]},
        "end": {"text": "e"},
    }
    story = _story(raw)
    scenes = dict(story.scenes)
    for i, effect in enumerate(effects):
        nxt = f"s{i + 1}" if i + 1 < len(effects) else "hub"
        scenes[f"s{i}"] = Scene(
            f"s{i}",
            "t",
            (
                replace(
                    Scene.from_dict("x", {"text": "t", "choices": [_go(nxt)]}).choices[
                        0
                    ],
                    effect=effect,
                ),
            ),
        )
    scenes["s0"] = replace(scenes["s0"], region=Region(exits=("hub",)))
    story = replace(story, scenes=scenes)
    [row] = rows(story).values()
    keys = frozenset({(FLAG, "a"), (FLAG, "b"), (VAR, "x")})
    [outcome] = summarize(story, row, GameState("s0"), keys, 1000)
    folded = GameState(vars={"x": 0})
    for effect in effects:
        apply_effect(effect, folded)
    changed = dict(outcome.effect)
    for name in names:
        written = [v for e in effects for n, v in e.set_flags if n == name]
        if written:
            assert changed[(FLAG, name)] == (name in folded.flags)
    if any(e.var_ops for e in effects):
        op, value = changed.get((VAR, "x"), ("inc", 0))
        assert (value if op == "set" else 0 + value) == folded.vars["x"]


def test_a_saturated_arrival_still_sums_exactly() -> None:
    # An arrival standing for "3 or more" (stored as infinity) must
    # still report the net change, never infinity.
    raw = {
        "hub": {
            "text": "h",
            "choices": [_go("y"), _if("end", {"vars": {"x": {"gte": 9}}})],
        },
        "y": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"vars": ["x"]}},
            "choices": [
                _if(
                    "hub",
                    {"vars": {"x": {"gte": 3}}},
                    effect={"vars": {"x": {"inc": 1}}},
                )
            ],
        },
        "end": {"text": "e"},
    }
    story = _story(raw)
    [row] = rows(story).values()
    keys = summary_keys(story, row)
    [outcome] = summarize(
        story, row, GameState("y", vars={"x": float("inf")}), keys, 100
    )
    assert outcome == Outcome("hub", False, (((VAR, "x"), ("inc", 1)),))
    assert outcome.text() == "leave by 'hub' having added 1 to 'x'"


def test_outcomes_read_for_an_author() -> None:
    effect = (
        ((FLAG, "f"), True),
        ((FLAG, "g"), False),
        ((ITEM, "i"), True),
        ((ITEM, "j"), False),
        ((VAR, "x"), ("inc", 2)),
        ((VAR, "y"), ("inc", -1)),
        ((VAR, "z"), ("set", 3)),
    )
    assert Outcome("hub", False, effect).text() == (
        "leave by 'hub' having set 'f', cleared 'g', gained item 'i', lost item "
        "'j', added 2 to 'x', took 1 from 'y' and set 'z' to 3"
    )
    assert Outcome("end", True).text() == "end at 'end' changing nothing"
    assert (
        Outcome("hub", False, (((FLAG, "f"), True),)).text()
        == "leave by 'hub' having set 'f'"
    )


def test_summary_keys_are_read_outside() -> None:
    raw = {
        "hub": {
            "text": "h",
            "paragraphs": [{"if": {"all": ["para"]}, "text": "p"}],
            "choices": [_go("y"), _go("z"), _go("end")],
        },
        "y": {
            "text": "y",
            "region": {"exits": ["hub"]},
            "choices": [
                _go(
                    "hub",
                    effect={
                        "flags": {
                            "para": True,
                            "termed": True,
                            "inside": True,
                            "assumed": True,
                            "shown": True,
                        },
                        "items": {"add": ["held"]},
                        "vars": {"gold": {"inc": 1}, "own": {"inc": 1}},
                    },
                ),
                _if("hub", {"all": ["inside"]}),
            ],
        },
        "z": {
            "text": "z",
            "region": {"exits": ["hub"], "assume": {"all": ["assumed"]}},
            "choices": [_go("hub"), _go("w")],
        },
        "w": {"text": "w", "region": {"exits": ["hub"]}, "choices": [_go("hub")]},
        "end": {"text": "e"},
    }
    story = _story(
        raw,
        terms=parse_terms(
            {"t": {"cases": [{"if": {"all": ["termed"]}, "text": "x"}], "else": "y"}}
        ),
        addons=(
            AddonSpec("undo"),
            AddonSpec("status", {"vars": ["gold"], "flags": ["shown"], "items": True}),
        ),
    )
    keys = summary_keys(story, rows(story)["y"])
    assert keys == {
        (FLAG, "para"),
        (FLAG, "termed"),
        (FLAG, "assumed"),
        (FLAG, "shown"),
        (ITEM, "held"),
        (VAR, "gold"),
    }


# --------------------------------------------------------------------------- #
# Comparing against a stub
# --------------------------------------------------------------------------- #


def test_a_faithful_venture_equals_its_stub() -> None:
    assert compare_contracts(_story(VENTURE), _story(STUB)) == []
    # Pacing about inside changes nothing.
    pacing = json.loads(json.dumps(VENTURE))
    pacing["warm"]["choices"].append(_go("warm"))
    assert compare_contracts(_story(pacing), _story(STUB)) == []


def test_an_outcome_the_stub_does_not_allow_is_an_error() -> None:
    venture = json.loads(json.dumps(VENTURE))
    venture["spar"]["choices"][0]["effect"]["vars"]["court"]["inc"] = 2
    found = compare_contracts(_story(venture), _story(STUB))
    assert [f.code for f in found] == [
        "contract-extra-outcome",
        "contract-missing-outcome",
    ]
    assert found[0].message == (
        "arriving when bond is 1 (and 1 more arrival states), region 'yard' can "
        "leave by 'hub' having set 'debt' and added 2 to 'court'; the skeleton "
        "allows no such outcome"
    )
    assert found[1].message == (
        "arriving when bond is 1 (and 1 more arrival states), the skeleton "
        "promises that region 'yard' can leave by 'hub' having set 'debt' and "
        "added 1 to 'court', but the story never does"
    )
    assert found[0].severity.value == "error"


def test_a_difference_on_several_arrivals_is_named_once() -> None:
    stub = json.loads(json.dumps(STUB))
    for choice in stub["yard"]["choices"]:
        choice["effect"]["vars"]["court"]["inc"] = 5
    found = compare_contracts(_story(VENTURE), _story(stub))
    assert "(and 1 more arrival states)" in found[0].message


def test_the_declarations_must_match() -> None:
    stub = json.loads(json.dumps(STUB))
    stub["yard"]["region"]["exits"] = ["hub", "end"]
    assert _codes(_story(VENTURE), _story(stub)) == ["contract-declaration-differs"]


def test_a_stub_the_story_lacks_is_a_warning() -> None:
    venture = json.loads(json.dumps(VENTURE))
    del venture["yard"]["region"]
    [finding] = compare_contracts(_story(venture), _story(STUB))
    assert finding.code == "contract-region-missing"
    assert finding.severity.value == "warning"
    # A region only the story has is new work, not compared.
    assert compare_contracts(_story(VENTURE), _story(venture)) == []


def test_a_summary_that_never_finishes_is_reported() -> None:
    loop = json.loads(json.dumps(VENTURE))
    loop["cold"]["choices"].append(_go("cold", effect={"vars": {"court": {"inc": 1}}}))
    [finding] = compare_contracts(_story(loop), _story(STUB), max_states=50)
    assert finding.code == "contract-unsummarized"
    assert "its summary could not be finished within 50 states" in finding.message
    stub_loop = json.loads(json.dumps(STUB))
    stub_loop["yard"]["choices"].append(
        _go("yard", effect={"vars": {"court": {"inc": 1}}})
    )
    [finding] = compare_contracts(_story(VENTURE), _story(stub_loop), max_states=50)
    assert "the skeleton's summary" in finding.message
    # The soft-lock proof does not depend on it.
    assert all(r.proven for r in check_regions(_story(loop))[0])


def test_arrivals_that_cannot_be_listed_are_reported() -> None:
    venture = json.loads(json.dumps(VENTURE))
    venture["warm"]["choices"][1]["effect"]["vars"]["bond"] = {"inc": 0.5}
    [finding] = compare_contracts(_story(venture), _story(STUB))
    assert finding.code == "contract-unsummarized"
    assert "not always a whole number" in finding.message
    flags = [f"k{i}" for i in range(17)]
    wide = {
        "hub": {
            "text": "h",
            "choices": [
                _go("y"),
                _go("hub", effect={"flags": dict.fromkeys(flags, True)}),
                _go("end"),
            ],
        },
        "y": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"flags": flags}},
            "choices": [_if("hub", {"any": flags}), _go("hub")],
        },
        "end": {"text": "e"},
    }
    [finding] = compare_contracts(_story(wide), _story(wide))
    assert "too many" in finding.message


def test_a_var_with_too_many_arrival_values_is_reported() -> None:
    bounds = {"gte": 0, "lte": 99_999}
    raw = {
        "hub": {
            "text": "h",
            "choices": [_if("y", {"vars": {"x": bounds}}), _go("end")],
        },
        "y": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"vars": ["x"]},
                "assume": {"vars": {"x": bounds}},
            },
            "choices": [
                _if(
                    "hub",
                    {"vars": {"x": {"gte": 1}}},
                    effect={"vars": {"x": {"inc": -1}}},
                ),
                _go("hub", effect={"vars": {"x": {"inc": 1}}}),
            ],
        },
        "end": {"text": "e"},
    }
    [finding] = compare_contracts(_story(raw), _story(raw))
    assert "would be compared from 100000 arrival states" in finding.message


def test_once_choices_inside_are_played_both_ways() -> None:
    venture = json.loads(json.dumps(VENTURE))
    venture["cold"]["choices"].insert(
        0, _go("hub", once=True, effect={"flags": {"debt": True}})
    )
    found = compare_contracts(_story(venture), _story(STUB))
    assert [f.code for f in found] == ["contract-extra-outcome"]
    assert "can leave by 'hub' having set 'debt'" in found[0].message


def test_an_ending_inside_is_an_outcome() -> None:
    venture = json.loads(json.dumps(VENTURE))
    venture["cold"]["choices"] = [_go("dead")]
    venture["dead"] = {"text": "fell"}
    found = compare_contracts(_story(venture), _story(STUB))
    assert "region 'yard' can end at 'dead' changing nothing" in found[0].message
    stuck = json.loads(json.dumps(VENTURE))
    stuck["cold"]["choices"] = [_if("hub", {"all": ["never"]})]
    # A soft-lock is the walk's to report, not an outcome.
    found = compare_contracts(_story(stuck), _story(STUB))
    assert [f.code for f in found] == ["contract-missing-outcome"]


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #

#: The same venture written as two beat regions sharing the row "yard".
BEATS = {
    **VENTURE,
    "yard": {**VENTURE["yard"], "region": {**REGION, "exits": ["hub", "warm"]}},
    "warm": {
        **VENTURE["warm"],
        "region": {"exits": ["hub"], "row": "yard"},
    },
}


def test_a_row_of_regions_is_compared_as_one() -> None:
    story = _story(BEATS)
    [row] = rows(story).values()
    assert (row.name, row.regions, row.exits) == ("yard", ("warm", "yard"), ("hub",))
    assert row.inside == {"yard", "cold", "warm", "spar"}
    assert compare_contracts(story, _story(STUB)) == []


def test_a_member_region_the_story_lost_is_reported() -> None:
    # A rewrite dropped a member's region; the row still has its entry.
    lost = json.loads(json.dumps(BEATS))
    del lost["warm"]["region"]
    found = compare_contracts(_story(lost), _story(BEATS))
    assert found[0].code == "contract-region-missing"
    assert found[0].scene == "warm"
    assert found[0].message == (
        "the skeleton's row 'yard' has region 'warm', which the story does not declare"
    )
    # Narrowed to the row (as checking one region is), it is still found.
    found = compare_contracts(_story(lost), _story(BEATS), only={"yard"})
    assert "contract-region-missing" in [f.code for f in found]


def test_a_row_needs_a_region_of_its_name() -> None:
    orphan = json.loads(json.dumps(BEATS))
    orphan["warm"]["region"]["row"] = "elsewhere"
    stub = json.loads(json.dumps(STUB))
    stub["yard"]["region"]["row"] = "elsewhere"
    stub["elsewhere"] = {"text": "x"}
    found = compare_contracts(_story(orphan), _story(stub))
    assert [f.code for f in found] == ["contract-row-entry"]
    assert (
        "the story's row 'elsewhere' has no region entered at a scene"
        in found[0].message
    )
    found = compare_contracts(
        _story(VENTURE | {"elsewhere": {"text": "x", "region": {}}}), _story(stub)
    )
    assert "the skeleton's row 'elsewhere'" in found[-1].message


def test_rows_group_the_walk_findings() -> None:
    story = _story(BEATS)
    results = check_regions(story)[0]
    assert [r.id for r in results] == ["warm", "yard"]


def test_a_row_parses_round_trips_and_merges() -> None:
    assert Scene.from_dict(
        "w", {"text": "t", "region": {"row": "yard"}}
    ).region == Region(row="yard")
    with pytest.raises(ContentError, match="'row' must be a string"):
        Scene.from_dict("w", {"text": "t", "region": {"row": 3}})
    story = _story(BEATS)
    assert bundle_story(story)["scenes"]["warm"]["region"]["row"] == "yard"
    assert parse_bundle(bundle_story(story)) == story
    pack = _story({"warm": {"text": "", "region": {"row": "other"}}})
    with pytest.raises(ContentError, match="moves region 'warm' to contract row"):
        merge_stories(story, pack)
    same = _story({"warm": {"text": "", "region": {"row": "yard"}}})
    assert merge_stories(story, same).scenes["warm"].region.row == "yard"  # type: ignore[union-attr]


# --------------------------------------------------------------------------- #
# The report and the CLI
# --------------------------------------------------------------------------- #


def test_analyze_story_compares_against_a_skeleton() -> None:
    report = analyze_story(_story(VENTURE), against=_story(STUB))
    assert report.findings == ()
    venture = json.loads(json.dumps(VENTURE))
    venture["cold"]["choices"][0]["effect"] = {}
    codes = [
        f.code for f in analyze_story(_story(venture), against=_story(STUB)).findings
    ]
    assert "contract-missing-outcome" in codes
    assert not analyze_story(_story(venture), against=_story(STUB)).ok


def _write(root: Path, scenes: dict[str, Any]) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), "utf-8")
    meta = {"title": "T", "start": "hub", "check": "regions"}
    (root / "meta.json").write_text(json.dumps(meta), "utf-8")
    return root


def test_check_against(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    story = _write(tmp_path / "story", VENTURE)
    stub = json.loads(json.dumps(STUB))
    stub["yard"]["choices"].pop()
    skeleton = _write(tmp_path / "skeleton", stub)
    assert main(["--story", str(story), "--check", "--against", str(skeleton)]) == 1
    assert "ERROR: arriving when bond is 1 (and 1 more" in capsys.readouterr().out
    assert (
        main(["--story", str(story), "--check", "--against", str(tmp_path / "no")]) == 2
    )
    assert "cannot load the skeleton" in capsys.readouterr().err


def test_an_initial_state_does_not_leak_into_arrivals() -> None:
    story = _story(VENTURE, initial=InitialState(flags=("debt",)))
    assert (
        compare_contracts(story, _story(STUB, initial=InitialState(flags=("debt",))))
        == []
    )


def test_a_comparison_can_be_narrowed_to_some_rows() -> None:
    venture = json.loads(json.dumps(VENTURE))
    venture["cold"]["choices"][0]["effect"] = {}
    story = _story(venture)
    assert compare_contracts(story, _story(STUB), only={"elsewhere"}) == []
    assert compare_contracts(story, _story(STUB), only={"yard"})
    assert row_of(_story(BEATS), "warm") == "yard"
    assert row_of(_story(BEATS), "yard") == "yard"


def test_a_focused_check_compares_only_its_own_row() -> None:
    venture = json.loads(json.dumps(BEATS))
    venture["cold"]["choices"][0]["effect"] = {}
    story = _story(venture)
    focused = analyze_story(story, regions=["warm"], against=_story(STUB))
    assert "contract-missing-outcome" in [f.code for f in focused.findings]
    # The yard's row still differs, but a check of the spar alone never looks.
    venture["spar"]["region"] = {"exits": ["hub"]}
    alone = analyze_story(_story(venture), regions=["spar"], against=_story(STUB))
    assert [f.code for f in alone.findings] == []


def test_a_contract_is_read_without_its_art() -> None:
    stub = json.loads(json.dumps(STUB))
    stub["yard"]["art"] = "map"
    skeleton = as_contract(_story(stub))
    assert skeleton.scenes["yard"].art is None and skeleton.art == {}
    assert compare_contracts(_story(VENTURE), skeleton) == []


def test_check_against_a_skeleton_without_its_art_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    story = _write(tmp_path / "story", VENTURE)
    stub = json.loads(json.dumps(STUB))
    stub["yard"]["art"] = "map"
    skeleton = _write(tmp_path / "skeleton", stub)
    assert main(["--story", str(story), "--check", "--against", str(skeleton)]) == 0
    assert "no structural problems found" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# A row entered at several regions
# --------------------------------------------------------------------------- #

#: A venue whose beats the hub enters by bond: 'yard' when it is 0, its row
#: mate 'kept' when it is 1 or more. The hub reads 'debt' and 'told'.
TIERS: dict[str, Any] = {
    "hub": {
        "text": "h",
        "choices": [
            _if("yard", {"vars": {"bond": {"eq": 0}}}),
            _if("kept", {"vars": {"bond": {"gte": 1}}}),
            _go("hub", effect={"vars": {"bond": {"inc": 1}}}),
            _if("end", {"all": ["debt"]}),
            _if("end", {"all": ["told"]}),
            _go("end"),
        ],
    },
    "yard": {
        "text": "y",
        "region": {"exits": ["hub"]},
        "choices": [_go("hub", effect={"flags": {"debt": True}})],
    },
    "kept": {
        "text": "k",
        "region": {"exits": ["hub"], "row": "yard"},
        "choices": [_go("hub")],
    },
    "end": {"text": "e"},
}


def test_every_region_the_hub_enters_is_compared() -> None:
    assert compare_contracts(_story(TIERS), _story(TIERS)) == []
    # The later beat newly sets a key the hub reads: the row must not match.
    told = json.loads(json.dumps(TIERS))
    told["kept"]["choices"][0]["effect"] = {"flags": {"told": True}}
    found = compare_contracts(_story(told), _story(TIERS))
    assert [f.code for f in found] == [
        "contract-extra-outcome",
        "contract-missing-outcome",
    ]
    assert found[0].message == (
        "on any arrival, region 'kept' (row 'yard') can leave by 'hub' having "
        "set 'told'; the skeleton allows no such outcome"
    )
    assert found[0].scene == "yard"


def test_a_member_entered_only_from_inside_the_row_is_not_a_way_in() -> None:
    inner = json.loads(json.dumps(TIERS))
    inner["hub"]["choices"][1] = _if("yard", {"vars": {"bond": {"gte": 1}}})
    inner["yard"]["choices"].append(_go("kept"))
    inner["yard"]["region"]["exits"] = ["hub", "kept"]
    rewritten = json.loads(json.dumps(inner))
    # Rewritten inside, 'kept' is still reached through 'yard' -- and only
    # compared from there.
    rewritten["kept"]["choices"][0]["effect"] = {"flags": {"told": True}}
    found = compare_contracts(_story(rewritten), _story(inner))
    assert [f.code for f in found] == [
        "contract-extra-outcome",
        "contract-missing-outcome",
    ]
    assert not any("(row 'yard')" in f.message for f in found)


def test_a_member_declared_differently_is_reported() -> None:
    moved = json.loads(json.dumps(TIERS))
    moved["kept"]["region"]["assume"] = {"vars": {"bond": {"gte": 1}}}
    found = compare_contracts(_story(moved), _story(TIERS))
    assert [f.code for f in found] == ["contract-declaration-differs"]
    assert found[0].message.startswith(
        "region 'kept' (row 'yard') is declared differently from the skeleton's"
    )
