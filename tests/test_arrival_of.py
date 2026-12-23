"""Which arrival state a real state enters a region in.

:meth:`RegionStatics.arrival_of` must number a state exactly as
:meth:`RegionStatics.arrivals` lists the class it falls in, so a witness
replayed into a region can be matched to the arrival it proves.
"""

from __future__ import annotations

from typing import Any

import pytest

from nanorpg.engine.analysis.regions import RegionStatics, region_statics
from nanorpg.engine.models import Scene, Story
from nanorpg.engine.state import GameState

_GATE: list[dict[str, Any]] = [
    {"label": "in", "goto": "yard"},
    {"label": "end", "goto": "end"},
    {"label": "up", "goto": "gate", "effect": {"vars": {"x": {"inc": 1}}}},
    {"label": "dn", "goto": "gate", "effect": {"vars": {"x": {"inc": -1}}}},
    {"label": "warm", "goto": "gate", "effect": {"flags": {"warm": True}}},
]


def _story(
    yard: dict[str, Any], start: str = "gate", gate: list[dict[str, Any]] = _GATE
) -> Story:
    raw = {
        "gate": {"text": "g", "choices": gate},
        "yard": {"text": "y", **yard},
        "end": {"text": "e"},
    }
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story("T", start, scenes, {}, check="regions")


def _statics(story: Story) -> RegionStatics:
    [statics] = region_statics(story, ["yard"])
    return statics


def _yard(steps: list[int], reads: dict[str, Any] | None = None) -> dict[str, Any]:
    choices = [
        {"label": "hi", "goto": "gate", "if": {"vars": {"x": {"gte": 2}}}},
        {"label": "lo", "goto": "gate", "if": {"vars": {"x": {"lte": 0}}}},
        *(
            {"label": "step", "goto": "yard", "effect": {"vars": {"x": {"inc": d}}}}
            for d in steps
        ),
    ]
    region = {
        "exits": ["gate"],
        "reads": reads or {"vars": ["x"]},
        "assume": {"vars": {"x": {"gte": -1, "lte": 4}}},
    }
    return {"region": region, "choices": choices}


def _shown(story: Story, state: GameState) -> str | None:
    """The description of the arrival ``state`` is numbered as, if any."""
    statics = _statics(story)
    listed = [a.describe(statics.live.bits) for a in statics.arrivals(story)]
    number = statics.arrival_of(story, state)
    return None if number is None else listed[number]


VALUES = [-3, -1, 0, 1, 2, 3, 9]


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        # Nothing inside does arithmetic on x: values between thresholds alike.
        (
            [],
            [
                "x is -1",
                "x is -1",
                "x is 0",
                "x is between 0 and 2 (e.g. 1)",
                "x is 2",
                "x is above 2 (e.g. 3)",
                "x is above 2 (e.g. 3)",
            ],
        ),
        # Counting up: every value below the top, then the top's class.
        ([1], [None, "x is -1", "x is 0", "x is 1", *["x is 2 or more"] * 3]),
        # Counting down: the bottom's class, then every value above it.
        ([-1], [*["x is 0 or less"] * 3, "x is 1", "x is 2", "x is 3", None]),
        # Both ways: every value the assume allows, one by one.
        ([1, -1], [None, "x is -1", "x is 0", "x is 1", "x is 2", "x is 3", None]),
    ],
)
def test_a_var_arrives_in_the_class_its_value_falls_in(
    steps: list[int], expected: list[str | None]
) -> None:
    story = _story(_yard(steps))
    found = [_shown(story, GameState("yard", vars={"x": v})) for v in VALUES]
    assert found == expected


def test_bits_and_vars_number_together() -> None:
    yard = _yard([], reads={"vars": ["x"], "flags": ["warm"]})
    yard["choices"].append({"label": "w", "goto": "gate", "if": {"all": ["warm"]}})
    story = _story(yard)
    warm = GameState("yard", flags={"warm"}, vars={"x": 3})
    assert _shown(story, warm) == "'warm' is set and x is above 2 (e.g. 3)"


def test_bits_the_assume_rules_out_are_no_arrival() -> None:
    yard = _yard([], reads={"vars": ["x"], "flags": ["warm"]})
    yard["region"]["assume"] = {"none": ["warm"]}
    yard["choices"].append({"label": "w", "goto": "gate", "if": {"all": ["warm"]}})
    story = _story(yard)
    assert _statics(story).arrival_of(story, GameState("yard", flags={"warm"})) is None


def test_a_region_nothing_leads_into() -> None:
    yard = {"region": {"exits": ["end"]}, "choices": [{"label": "e", "goto": "end"}]}
    at_start = _story(yard, start="yard")
    assert _statics(at_start).arrival_of(at_start, GameState("yard")) == 0
    lonely = _story(yard, gate=[{"label": "end", "goto": "end"}])
    assert _statics(lonely).arrival_of(lonely, GameState("yard")) is None
