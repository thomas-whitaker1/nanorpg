"""Var facts, cells and the enumerator behind the compositional checks."""

from __future__ import annotations

import itertools
import math
import random

import pytest

from nanorpg.engine.analysis.domains import (
    FLAG,
    ITEM,
    ONCE,
    Cell,
    Exclusive,
    Key,
    Valuation,
    VarFacts,
    apply_bits,
    bit_dimensions,
    cells,
    condition_cells,
    condition_keys,
    count_valuations,
    describe_valuation,
    holds,
    number,
    state_pairs,
    valuations,
    var_facts,
)
from nanorpg.engine.models import (
    Choice,
    Condition,
    CountCheck,
    Effect,
    InitialState,
    Scene,
    Story,
    VarCheck,
    VarOp,
)
from nanorpg.engine.state import compare

OPS = ("eq", "ne", "lt", "lte", "gt", "gte")
FREE = VarFacts(whole=False, low=-math.inf, high=math.inf, values=None)
WHOLE = VarFacts(whole=True, low=-math.inf, high=math.inf, values=None)


def _story(*effects: Effect, initial: InitialState | None = None) -> Story:
    choices = (Choice("stay", "a"), *(Choice("go", "a", effect=e) for e in effects))
    start = initial or InitialState()
    return Story("T", "a", {"a": Scene("a", "t", choices)}, {}, initial=start)


# --------------------------------------------------------------------------- #
# Var facts
# --------------------------------------------------------------------------- #


def test_facts_follow_every_write() -> None:
    story = _story(
        Effect(var_ops=(VarOp("up", "inc", 1), VarOp("both", "inc", 2))),
        Effect(var_ops=(VarOp("down", "inc", -1), VarOp("both", "inc", -1))),
        Effect(var_ops=(VarOp("half", "inc", 0.5), VarOp("set", "set", 7))),
        Effect(var_ops=(VarOp("set", "set", -3), VarOp("still", "inc", 0))),
        Effect(set_flags=(("f", True),)),
        initial=InitialState(vars=(("up", 2), ("down", 5), ("set", 1))),
    )
    facts = var_facts(story)
    assert facts["up"] == VarFacts(True, 2, math.inf, None)
    assert facts["down"] == VarFacts(True, -math.inf, 5, None)
    assert facts["both"] == VarFacts(True, -math.inf, math.inf, None)
    assert facts["half"] == VarFacts(False, 0, math.inf, None)
    # Only `set`: the start and the operands are every value it can hold.
    assert facts["set"] == VarFacts(True, -3, 7, frozenset({1, 7, -3}))
    # An `inc` of 0 changes nothing.
    assert facts["still"] == VarFacts()
    assert "unwritten" not in facts
    assert VarFacts() == VarFacts(True, 0, 0, frozenset({0}))


def test_a_fractional_start_is_not_whole() -> None:
    facts = var_facts(_story(initial=InitialState(vars=(("x", 0.5),))))
    assert facts["x"] == VarFacts(False, 0.5, 0.5, frozenset({0.5}))


# --------------------------------------------------------------------------- #
# Cells
# --------------------------------------------------------------------------- #


def test_thresholds_cut_the_line_into_points_and_intervals() -> None:
    inf = math.inf
    assert cells([2, 0], FREE) == (
        Cell(-inf, 0),
        Cell(0, 0),
        Cell(0, 2),
        Cell(2, 2),
        Cell(2, inf),
    )
    assert cells([], FREE) == (Cell(-inf, inf),)
    assert cells([], VarFacts()) == (Cell(0, 0),)


def test_cells_are_pruned_by_the_bounds() -> None:
    rising = VarFacts(whole=True, low=0, high=math.inf, values=None)
    # Below 0 is gone; 0 itself is a cut point.
    assert cells([3], rising) == (
        Cell(0, 0),
        Cell(0, 3),
        Cell(3, 3),
        Cell(3, math.inf),
    )
    falling = VarFacts(whole=False, low=-math.inf, high=1.5, values=None)
    assert cells([3], falling) == (Cell(-math.inf, 1.5), Cell(1.5, 1.5))


def test_a_whole_var_drops_cells_with_no_whole_number() -> None:
    assert cells([2, 3], WHOLE) == (
        Cell(-math.inf, 2),
        Cell(2, 2),
        Cell(3, 3),
        Cell(3, math.inf),
    )
    # 2.5 is not a whole number either.
    assert Cell(2.5, 2.5) not in cells([2.5], WHOLE)
    assert Cell(2, 3) in cells([2, 3], FREE)


def test_a_var_no_inc_changes_holds_only_its_listed_values() -> None:
    # The return-register shape: callers `set` a constant, a rite reads `eq`.
    register = VarFacts(whole=True, low=0, high=3, values=frozenset({0, 1, 3}))
    assert cells([1, 2, 3], register) == (Cell(0, 0), Cell(1, 1), Cell(3, 3))


def test_adjacent_floats_leave_nothing_between_them() -> None:
    low = 0.5
    high = math.nextafter(low, math.inf)
    assert Cell(low, high) not in cells([low, high], FREE)
    wide = math.nextafter(high, math.inf)
    assert Cell(low, wide) in cells([low, wide], FREE)


def test_an_integer_can_live_between_two_huge_floats() -> None:
    # 2**53 and the next float, 2**53 + 2: no float between them, but the
    # whole number 2**53 + 1 (a Python int) is, and a var can hold it.
    low, high = 2.0**53, 2.0**53 + 2
    (cell,) = (c for c in cells([low, high], WHOLE) if not c.point and c.low == low)
    assert cell == Cell(low, high)
    assert cell.sample() == 2**53 + 1
    for op in OPS:
        assert cell.holds(op, low) == compare(op, 2**53 + 1, low)


@pytest.mark.parametrize("seed", range(60))
def test_a_cell_answers_as_every_value_in_it_does(seed: int) -> None:
    rng = random.Random(seed)
    pool = [-3, -1, 0, 0.5, 1, 2, 2.25, 7, 1e17, 2.0**53]
    thresholds = rng.sample(pool, rng.randint(1, 5))
    found = cells(thresholds, FREE)
    for _ in range(40):
        value = rng.choice([*pool, rng.uniform(-10, 10), rng.randint(-20, 20)])
        (cell,) = [
            c
            for c in found
            if (c.point and c.low == value) or (not c.point and c.low < value < c.high)
        ]
        for t in thresholds:
            for op in OPS:
                assert cell.holds(op, t) == compare(op, value, t), (op, value, t)


def test_a_threshold_inside_an_open_cell_is_refused() -> None:
    with pytest.raises(ValueError, match="lies inside the cell"):
        Cell(0, 4).holds("gte", 2)


@pytest.mark.parametrize(
    ("cell", "text"),
    [
        (Cell(3, 3), "x is 3"),
        (Cell(2.5, 2.5), "x is 2.5"),
        (Cell(2, 4), "x is between 2 and 4 (e.g. 3)"),
        (Cell(2, 2.5), "x is between 2 and 2.5 (e.g. 2.25)"),
        (
            Cell(1.0, math.nextafter(math.nextafter(1.0, 2), 2)),
            "x is between 1 and 1.0000000000000004 (e.g. 1.0000000000000002)",
        ),
        (Cell(-math.inf, 2), "x is below 2 (e.g. 1)"),
        (Cell(-math.inf, 2.5), "x is below 2.5 (e.g. 2)"),
        (Cell(5, math.inf), "x is above 5 (e.g. 6)"),
        (Cell(-math.inf, math.inf), "x is any value (e.g. 0)"),
    ],
)
def test_a_cell_reads_for_an_author(cell: Cell, text: str) -> None:
    assert cell.describe("x") == text
    assert cell.point or cell.low < cell.sample() < cell.high
    assert not cell.point or cell.sample() == cell.low


def test_numbers_print_plainly() -> None:
    assert number(3.0) == "3"
    assert number(3) == "3"
    assert number(2.5) == "2.5"
    assert number(1e17) == "1e+17"


# --------------------------------------------------------------------------- #
# The enumerator
# --------------------------------------------------------------------------- #

A, B, C, D = ((FLAG, n) for n in "abcd")
COIN = (ITEM, "coin")


def test_ungrouped_bits_take_both_values() -> None:
    assert bit_dimensions([B, A]) == [
        (frozenset(), frozenset({A})),
        (frozenset(), frozenset({B})),
    ]
    assert count_valuations([A, B, COIN], {}) == 8


def test_a_group_is_none_or_one_member() -> None:
    group = Exclusive((A, B, C))
    assert bit_dimensions([A, B, C, D], [group]) == [
        (frozenset(), frozenset({A}), frozenset({B}), frozenset({C})),
        (frozenset(), frozenset({D})),
    ]
    assert count_valuations([A, B, C, D], {}, [group]) == 8


def test_exactly_one_drops_none_only_when_every_member_is_read() -> None:
    group = Exclusive((A, B, C), exactly_one=True)
    assert bit_dimensions([A, B, C], [group]) == [
        (frozenset({A}), frozenset({B}), frozenset({C}))
    ]
    # Read in part, exactly-one says only "at most one of these".
    assert bit_dimensions([A, B], [group]) == [
        (frozenset(), frozenset({A}), frozenset({B}))
    ]


def test_vars_take_each_cell() -> None:
    x = cells([1], WHOLE)
    found = list(valuations([A], {"x": x}))
    assert len(found) == count_valuations([A], {"x": x}) == 6
    assert found[0] == Valuation(frozenset(), {"x": x[0]})
    assert found[-1] == Valuation(frozenset({A}), {"x": x[-1]})


def _brute(keys: list[Key], groups: list[Exclusive]) -> set[frozenset[Key]]:
    out: set[frozenset[Key]] = set()
    for bits in itertools.product([False, True], repeat=len(keys)):
        on = frozenset(k for k, b in zip(keys, bits, strict=True) if b)
        ok = True
        for group in groups:
            members = on & set(group.members)
            whole = set(group.members) <= set(keys)
            if len(members) > 1 or (group.exactly_one and whole and not members):
                ok = False
        if ok:
            out.add(on)
    return out


@pytest.mark.parametrize("seed", range(80))
def test_the_enumerator_is_the_brute_force_product(seed: int) -> None:
    rng = random.Random(seed)
    universe = [(FLAG, f"f{i}") for i in range(6)] + [(ITEM, f"i{i}") for i in range(3)]
    rng.shuffle(universe)
    groups: list[Exclusive] = []
    at = 0
    while at < len(universe) - 1 and rng.random() < 0.6:
        size = rng.randint(2, 3)
        groups.append(Exclusive(tuple(universe[at : at + size]), rng.random() < 0.5))
        at += size
    keys = rng.sample(universe, rng.randint(0, len(universe)))
    found = [v.bits for v in valuations(keys, {}, groups)]
    assert len(found) == len(set(found)) == count_valuations(keys, {}, groups)
    assert set(found) == _brute(keys, groups)


# --------------------------------------------------------------------------- #
# Conditions and effects on a valuation
# --------------------------------------------------------------------------- #


def test_holds_reads_every_part_of_the_grammar() -> None:
    x = {"x": Cell(2, 2)}
    v = Valuation(frozenset({A, COIN}), x)
    assert holds(None, v)
    assert holds(Condition(all_flags=("a",), items=("coin",)), v)
    assert not holds(Condition(all_flags=("b",)), v)
    assert holds(Condition(any_flags=("a", "b")), v)
    assert not holds(Condition(any_flags=("b", "c")), v)
    assert not holds(Condition(none_flags=("a",)), v)
    assert not holds(Condition(items=("key",)), v)
    assert holds(Condition(var_checks=(VarCheck("x", "gte", 2),)), v)
    assert not holds(Condition(var_checks=(VarCheck("x", "gt", 2),)), v)
    two = CountCheck(("a", "a"), ("coin",), (("eq", 3),))
    assert holds(Condition(count=two), v)
    assert not holds(Condition(count=CountCheck(("b",), (), (("gte", 1),))), v)


def test_condition_cells_cut_each_var_at_its_thresholds() -> None:
    gate = Condition(var_checks=(VarCheck("x", "gte", 2), VarCheck("y", "eq", 1)))
    facts = {"x": VarFacts(True, 0, math.inf, None)}
    found = condition_cells([None, gate], facts)
    assert found == {
        "x": (Cell(0, 0), Cell(0, 2), Cell(2, 2), Cell(2, math.inf)),
        # Nothing writes y: it is always 0.
        "y": (Cell(0, 0),),
    }


def test_condition_keys_are_its_bits() -> None:
    assert condition_keys(None) == set()
    cond = Condition(
        all_flags=("a",),
        any_flags=("b",),
        none_flags=("c",),
        items=("coin",),
        count=CountCheck(("d",), ("gem",), (("gte", 1),)),
        var_checks=(VarCheck("x", "eq", 1),),
    )
    assert condition_keys(cond) == {A, B, C, D, COIN, (ITEM, "gem")}


def test_apply_bits_writes_as_the_engine_does() -> None:
    assert apply_bits(None, frozenset({A})) == frozenset({A})
    effect = Effect(
        set_flags=(("a", True), ("b", True), ("a", False)),
        add_items=("coin", "gem"),
        remove_items=("gem",),
    )
    assert apply_bits(effect, frozenset({C})) == frozenset({B, C, COIN})


def test_a_valuation_reads_as_a_sentence_and_as_data() -> None:
    keys = [A, B, COIN, (ITEM, "gem"), (ONCE, "hall#2"), (ONCE, "hall#3")]
    v = Valuation(frozenset({A, COIN, (ONCE, "hall#2")}), {"x": Cell(1, 1)})
    assert describe_valuation(v, keys) == (
        "'a' is set, 'b' is unset, item 'coin' is held, item 'gem' is not held, "
        "'hall' choice 2 has been taken, 'hall' choice 3 has not been taken and "
        "x is 1"
    )
    assert state_pairs(v, keys) == (
        ("flag a", "set"),
        ("flag b", "unset"),
        ("item coin", "held"),
        ("item gem", "not held"),
        ("once hall#2", "taken"),
        ("once hall#3", "not taken"),
        ("var x", "1"),
    )
    assert describe_valuation(Valuation(frozenset()), []) == ""
    assert describe_valuation(Valuation(frozenset({A})), [A]) == "'a' is set"
