"""Content numbers stay below 2**52, where ints and floats agree.

Past 2**53 an int and a float of the same whole number add differently --
``3.0 + 2**60 == 2**60`` but ``3 + 2**60`` is exact -- so play (which keeps
whatever the JSON held) and the analysis (which lists arrival values as ints,
and dedups states by ``==``) could disagree. Story numbers are therefore
refused at or above 2**52, and below it the two kinds behave alike.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from benchmarks.regiongen import engine_walk
from nanorpg.engine.analysis import analyze_story, walk_states
from nanorpg.engine.models import ContentError, InitialState, Scene, Story


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(raw: dict[str, Any], **initial: Any) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(
        "T", "hub", scenes, {}, initial=InitialState.from_dict(initial), check="regions"
    )


def _r10(big: float) -> dict[str, Any]:
    """R10: a region adds `big` to x and gates on `gt big` (x arrives <= 3)."""
    return {
        "hub": {
            "text": "h",
            "choices": [_if("yard", {"vars": {"x": {"lte": 3}}}), _go("end")],
        },
        "yard": {
            "text": "y",
            "region": {
                "exits": ["hub"],
                "reads": {"vars": ["x"]},
                "assume": {"vars": {"x": {"lte": 3}}},
            },
            "choices": [_go("mid", effect={"vars": {"x": {"inc": big}}})],
        },
        "mid": {"text": "m", "choices": [_if("hub", {"vars": {"x": {"gt": big}}})]},
        "end": {"text": "e"},
    }


def test_r10_a_float_and_an_int_past_the_limit_cannot_be_written() -> None:
    # 3.0 + 2**60 is 2**60 in play, but 3 + 2**60 is not: refused outright.
    with pytest.raises(ContentError, match="too large"):
        _story(_r10(2**60), vars={"x": 3.0})


@pytest.mark.parametrize("start", [3, 3.0])
def test_r10_below_the_limit_play_and_the_check_agree(start: float) -> None:
    story = _story(_r10(2**51), vars={"x": start})
    engine = engine_walk(story)
    assert engine is not None
    assert engine[0] == set()  # 3 + 2**51 > 2**51, for an int or a float
    report = analyze_story(story)
    assert [f.code for f in report.findings] == []


def _b2(big: float) -> dict[str, Any]:
    """B2: x set to `big` as an int on one path and a float on the other."""
    return {
        "hub": {
            "text": "h",
            "choices": [
                _go("mid", effect={"vars": {"x": {"set": int(big)}}}),
                _go("mid", effect={"vars": {"x": {"set": float(big)}}}),
            ],
        },
        "mid": {
            "text": "m",
            "choices": [_go("gate", effect={"vars": {"x": {"inc": 1}}})],
        },
        "gate": {"text": "g", "choices": [_if("end", {"vars": {"x": {"gt": big}}})]},
        "end": {"text": "e"},
    }


def test_b2_the_whole_walk_cannot_be_fed_an_int_and_a_float_it_would_merge() -> None:
    # The whole walk dedups states by ==, so int 2**53 and float 2**53 were one
    # state -- but only the float one strands after `inc 1`. Refused now.
    with pytest.raises(ContentError, match="too large"):
        _story(_b2(2**53))


def test_b2_below_the_limit_the_whole_walk_agrees_with_play() -> None:
    story = replace(_story(_b2(2**51)), check="whole")
    engine = engine_walk(story)
    assert engine is not None
    walk = walk_states(story)
    assert {s for s in walk.dead_ends if story.scenes[s].choices} == engine[0] == set()
