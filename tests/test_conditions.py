"""Condition evaluation: flags (all/any/none), items, and numeric var ops."""

from __future__ import annotations

import pytest

from nanorpg.engine.models import Condition, VarCheck
from nanorpg.engine.state import GameState, evaluate


def test_no_condition_is_always_true() -> None:
    assert evaluate(None, GameState()) is True


def test_empty_condition_is_always_true() -> None:
    assert evaluate(Condition(), GameState()) is True


def test_all_flags_require_every_flag() -> None:
    cond = Condition(all_flags=("a", "b"))
    assert evaluate(cond, GameState(flags={"a", "b"})) is True
    assert evaluate(cond, GameState(flags={"a"})) is False


def test_any_flags_require_at_least_one() -> None:
    cond = Condition(any_flags=("a", "b"))
    assert evaluate(cond, GameState(flags={"b"})) is True
    assert evaluate(cond, GameState(flags={"c"})) is False


def test_none_flags_forbid_all_listed() -> None:
    cond = Condition(none_flags=("danger",))
    assert evaluate(cond, GameState()) is True
    assert evaluate(cond, GameState(flags={"danger"})) is False


def test_items_require_every_item() -> None:
    cond = Condition(items=("lantern", "key"))
    assert evaluate(cond, GameState(inventory=["lantern", "key", "coin"])) is True
    assert evaluate(cond, GameState(inventory=["lantern"])) is False


@pytest.mark.parametrize(
    ("op", "threshold", "value", "expected"),
    [
        ("eq", 10, 10, True),
        ("eq", 10, 9, False),
        ("ne", 10, 9, True),
        ("ne", 10, 10, False),
        ("lt", 5, 4, True),
        ("lt", 5, 5, False),
        ("lte", 5, 5, True),
        ("lte", 5, 6, False),
        ("gt", 5, 6, True),
        ("gt", 5, 5, False),
        ("gte", 5, 5, True),
        ("gte", 5, 4, False),
    ],
)
def test_var_comparison_ops(
    op: str, threshold: int, value: int, expected: bool
) -> None:
    cond = Condition(var_checks=(VarCheck("gold", op, threshold),))
    assert evaluate(cond, GameState(vars={"gold": value})) is expected


def test_missing_var_defaults_to_zero() -> None:
    assert (
        evaluate(Condition(var_checks=(VarCheck("gold", "eq", 0),)), GameState())
        is True
    )
    assert (
        evaluate(Condition(var_checks=(VarCheck("gold", "gt", 0),)), GameState())
        is False
    )


def test_multiple_checks_on_one_var_are_anded() -> None:
    cond = Condition(var_checks=(VarCheck("g", "gte", 10), VarCheck("g", "lt", 20)))
    assert evaluate(cond, GameState(vars={"g": 15})) is True
    assert evaluate(cond, GameState(vars={"g": 25})) is False


def test_all_present_fields_must_pass_together() -> None:
    cond = Condition(
        all_flags=("lit",), items=("lantern",), var_checks=(VarCheck("g", "gte", 5),)
    )
    passing = GameState(flags={"lit"}, inventory=["lantern"], vars={"g": 5})
    assert evaluate(cond, passing) is True
    # Drop the item: the AND fails even though flag and var still pass.
    assert evaluate(cond, GameState(flags={"lit"}, vars={"g": 5})) is False
