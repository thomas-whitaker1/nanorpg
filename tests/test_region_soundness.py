"""Named counterexamples for the regions proof (design 10.3).

Each fixture makes one soundness condition fail deterministically when the
code that keeps it is removed, where random stories might take many seeds to
notice. Every fixture is checked against a
brute-force walk of the real engine, so it is a real soft-lock that is missed.
"""

from __future__ import annotations

from typing import Any

from benchmarks.regiongen import engine_walk
from nanorpg.engine.analysis import analyze_story
from nanorpg.engine.models import InitialState, Scene, Story


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(raw: dict[str, Any], start: str = "hub", **initial: Any) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(
        "T", start, scenes, {}, initial=InitialState.from_dict(initial), check="regions"
    )


def _flagged(story: Story) -> set[str]:
    report = analyze_story(story)
    assert all(r.proven for r in report.regions)
    voiding = [f for f in report.findings if f.code.startswith(("region-", "group-"))]
    assert all(f.severity.value == "warning" for f in voiding)
    return {
        f.scene
        for f in report.findings
        if f.code in ("region-softlock", "not-total", "not-total-undecided")
    }


def _real(story: Story) -> set[str]:
    found = engine_walk(story)
    assert found is not None
    return found[0]


def test_i1_an_unentered_start_region_starts_from_the_initial_bits() -> None:
    # The start is a region nothing else leads into, so it is checked from the
    # starting state alone -- which holds the flag and the item.
    raw = {
        "hub": {
            "text": "h",
            "region": {"reads": {"flags": ["f"], "items": ["coin"]}},
            "choices": [
                _if("end", {"none": ["f"]}),
                _if("end", {"count": {"items": ["coin"], "eq": 0}}),
            ],
        },
        "end": {"text": "e"},
    }
    story = _story(raw, flags=["f"], items=["coin"])
    assert _real(story) == {"hub"}
    assert _flagged(story) == {"hub"}


def test_l1_x6_a_one_time_way_out_does_not_make_a_scene_total() -> None:
    # The second visit finds the one-time choice gone and `f` unset: stranded.
    raw = {
        "hub": {"text": "h", "choices": [_go("room"), _go("end")]},
        "room": {
            "text": "r",
            "choices": [_go("hub", once=True), _if("hub", {"all": ["f"]})],
        },
        "end": {"text": "e"},
        "never": {"text": "n", "choices": [_go("hub", effect={"flags": {"f": True}})]},
    }
    story = _story(raw)
    assert _real(story) == {"room"}
    assert _flagged(story) == {"room"}


def test_l5_a_region_exit_is_still_linted() -> None:
    # `gate` is the exit of region `yard`, not a member: the lint must check it.
    raw = {
        "hub": {"text": "h", "choices": [_go("yard"), _go("end")]},
        "yard": {"text": "y", "region": {"exits": ["gate"]}, "choices": [_go("gate")]},
        "gate": {"text": "g", "choices": [_if("hub", {"all": ["f"]})]},
        "end": {"text": "e"},
        "never": {"text": "n", "choices": [_go("hub", effect={"flags": {"f": True}})]},
    }
    story = _story(raw)
    assert _real(story) == {"gate"}
    assert _flagged(story) == {"gate"}


def test_k1_a_when_beside_an_if_is_read_on_arrival() -> None:
    # The only way out hides (`when`) while `w` is set, and the hub can set
    # it; its `if` reads `z`, which nothing sets.
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _go("hub", effect={"flags": {"w": True}}),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"flags": ["w"]}},
            "choices": [_if("hub", {"none": ["z"]}, when={"none": ["w"]})],
        },
        "end": {"text": "e"},
    }
    story = _story(raw)
    assert _real(story) == {"yard"}
    assert _flagged(story) == {"yard"}


def test_k2_a_when_threshold_cuts_the_arrival_classes() -> None:
    # x arrives as 0..4; the way out hides while x is exactly 2.
    raw = {
        "hub": {
            "text": "h",
            "choices": [
                _go("yard"),
                _if(
                    "hub",
                    {"vars": {"x": {"lt": 4}}},
                    effect={"vars": {"x": {"inc": 1}}},
                ),
                _go("end"),
            ],
        },
        "yard": {
            "text": "y",
            "region": {"exits": ["hub"], "reads": {"vars": ["x"]}},
            "choices": [
                _if("hub", {"vars": {"x": {"gte": 0}}}, when={"vars": {"x": {"ne": 2}}})
            ],
        },
        "end": {"text": "e"},
    }
    story = _story(raw)
    assert _real(story) == {"yard"}
    assert _flagged(story) == {"yard"}
