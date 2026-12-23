"""Finite views of a story's state, for proofs that do not walk it.

The whole-story walk (:mod:`.walk`) answers questions by visiting every state
play can reach. The compositional checks answer them per scene and per region
instead, by deciding a condition over *every valuation* of the few keys it
reads -- which needs three small, exact pieces, kept here:

- **Var facts** (:class:`VarFacts`): what every state of every play satisfies
  for one var, derived from ``initial`` and every effect -- whether it is
  always a whole number, its lowest and highest possible value, and (for a var
  no ``inc`` changes) the finite set of values it can hold. Each is an
  invariant by induction over transitions; nothing is declared or trusted.
- **Cells** (:class:`Cell`): the cut points a set of conditions compares a var
  with split the number line into points and the open intervals between them.
  Every comparison is constant on a cell, so a cell is decided *symbolically*
  (:meth:`Cell.holds`), never through a representative number, which
  fractions and very large floats would defeat. Cells nothing can inhabit are
  pruned exactly.
- **The enumerator** (:func:`valuations`): every valuation of a small key set
  that the invariants allow. Members of an exclusive group (:class:`Exclusive`)
  are enumerated jointly -- "none of them" plus each one alone, not every
  subset -- and each var takes one value per cell.

Keys are ``(kind, name)`` pairs: ``"flag"``, ``"item"`` and ``"once"`` (the
consumed bit of a one-time choice, named by its ``scene#index``) are bits;
vars are carried separately, as cells.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from nanorpg.engine.models import Condition, CountCheck, Effect, Story
from nanorpg.engine.state import compare

__all__ = [
    "FLAG",
    "ITEM",
    "LINT_CAP",
    "ONCE",
    "Cell",
    "Exclusive",
    "Key",
    "Valuation",
    "VarFacts",
    "apply_bits",
    "bit_dimensions",
    "cells",
    "condition_cells",
    "condition_keys",
    "count_valuations",
    "describe_valuation",
    "exclusives",
    "holds",
    "never_set",
    "number",
    "state_pairs",
    "valuations",
    "var_facts",
]

#: The kinds of bit a :data:`Key` names.
FLAG = "flag"
ITEM = "item"
ONCE = "once"

#: One bit of state: ``(kind, name)``, kind one of FLAG, ITEM, ONCE.
Key = tuple[str, str]

#: The most valuations one decision may enumerate (a scene's choices, one
#: effect against the groups) before it reports "too wide to decide" instead.
#: None samples: above the cap, the answer is the honest "undecided".
LINT_CAP = 65_536


def number(value: float) -> str:
    """A var value or threshold as an author reads it: ``3``, ``2.5``, ``1e+17``."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    return str(value)


# --------------------------------------------------------------------------- #
# Var facts
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class VarFacts:
    """What every state of every play satisfies for one var.

    ``whole``: the var always holds a whole number (its starting value and
    every ``inc`` and ``set`` operand are whole, and whole numbers are closed
    under adding and assigning whole numbers). ``low`` / ``high``: no
    transition can take it below / above these (``-inf`` / ``inf`` once any
    ``inc`` can lower / raise it). ``values``: when no ``inc`` changes it at
    all, the finite set it can hold -- its start and every ``set`` operand --
    else ``None``. The defaults describe a var nothing writes: always 0.
    """

    whole: bool = True
    low: float = 0
    high: float = 0
    values: frozenset[float] | None = frozenset({0})


def var_facts(story: Story) -> dict[str, VarFacts]:
    """:class:`VarFacts` for every var ``story`` gives a value or writes.

    A var absent from the result is never written: it is always 0, which is
    what :class:`VarFacts` defaults to.
    """
    start = dict(story.initial.vars)
    incs: dict[str, list[float]] = {}
    sets: dict[str, list[float]] = {}
    for scene in story.scenes.values():
        for choice in scene.choices:
            if choice.effect is not None:
                for op in choice.effect.var_ops:
                    kind = sets if op.op == "set" else incs
                    kind.setdefault(op.name, []).append(op.value)
    facts: dict[str, VarFacts] = {}
    for name in {*start, *incs, *sets}:
        first = start.get(name, 0)
        steps = [d for d in incs.get(name, []) if d != 0]
        landings = [first, *sets.get(name, [])]
        up = any(d > 0 for d in steps)
        down = any(d < 0 for d in steps)
        facts[name] = VarFacts(
            whole=all(float(v).is_integer() for v in (*landings, *steps)),
            low=-math.inf if down else min(landings),
            high=math.inf if up else max(landings),
            values=None if steps else frozenset(landings),
        )
    return facts


# --------------------------------------------------------------------------- #
# Cells
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, order=True)
class Cell:
    """A point (``low == high``) or the open interval ``(low, high)``.

    Built by :func:`cells` from a set of cut points, so no cut point lies
    strictly inside an open cell; every comparison with a cut point therefore
    answers the same for every number in the cell.
    """

    low: float
    high: float

    @property
    def point(self) -> bool:
        """Whether this is a single value rather than an open interval."""
        return self.low == self.high

    def holds(self, op: str, threshold: float) -> bool:
        """Whether every number in the cell passes ``op threshold``.

        ``threshold`` must be one of the cut points the cell was built from
        (or outside the cell altogether); one strictly inside an open cell
        would split it, and asking is a programming error.
        """
        if self.point:
            return compare(op, self.low, threshold)
        if self.low < threshold < self.high:
            raise ValueError(
                f"threshold {threshold!r} lies inside the cell {self!r}; "
                "build the cells with it as a cut point"
            )
        if op == "eq":
            return False
        if op == "ne":
            return True
        if op in ("lt", "lte"):
            return self.high <= threshold
        return self.low >= threshold

    def sample(self) -> float:
        """A number inside the cell -- whole when the cell holds one.

        Only called on a cell :func:`cells` kept, which is inhabited.
        """
        if self.point:
            return self.low
        if self.low == -math.inf:
            return 0 if self.high == math.inf else math.ceil(self.high) - 1
        whole = math.floor(self.low) + 1
        if whole < self.high:
            return whole
        # The midpoint reads best; the next float up is the exact fallback
        # should rounding ever land the midpoint on an end.
        middle = self.low / 2 + self.high / 2
        inside = self.low < middle < self.high
        return middle if inside else math.nextafter(self.low, math.inf)

    def text(self, example_value: float | None = None) -> str:
        """``3``, ``between 2 and 4 (e.g. 3)``, ``above 5 (e.g. 6)``...

        ``example_value`` replaces the example, for a caller that knows which
        value in the cell it means.
        """
        if self.point:
            return number(self.low)
        shown = self.sample() if example_value is None else example_value
        example = f"(e.g. {number(shown)})"
        if self.low == -math.inf and self.high == math.inf:
            return f"any value {example}"
        if self.low == -math.inf:
            return f"below {number(self.high)} {example}"
        if self.high == math.inf:
            return f"above {number(self.low)} {example}"
        return f"between {number(self.low)} and {number(self.high)} {example}"

    def describe(self, name: str) -> str:
        """``x is 3``, ``x is between 2 and 4 (e.g. 3)``, ``x is above 5 (e.g. 6)``."""
        return f"{name} is {self.text()}"


def _integer_inside(low: float, high: float) -> bool:
    """Whether some whole number lies strictly between ``low`` and ``high``."""
    if low == -math.inf or high == math.inf:
        return True
    # Exact: math.floor gives a Python int, compared with a float exactly.
    return math.floor(low) + 1 < high


def _inhabited(cell: Cell, facts: VarFacts) -> bool:
    """Whether some value the var can hold lies in ``cell`` (see :func:`cells`)."""
    if facts.values is not None:
        return cell.point and cell.low in facts.values
    if cell.point:
        in_range = facts.low <= cell.low <= facts.high
        return in_range and (not facts.whole or float(cell.low).is_integer())
    if cell.high <= facts.low or cell.low >= facts.high:
        return False
    if _integer_inside(cell.low, cell.high):
        return True
    # No whole number inside: a whole var cannot be there; any other needs a
    # float strictly inside (two adjacent floats have none between them).
    return not facts.whole and math.nextafter(cell.low, math.inf) < cell.high


def cells(thresholds: Iterable[float], facts: VarFacts) -> tuple[Cell, ...]:
    """The cells a var's ``thresholds`` cut the line into, pruned by ``facts``.

    The finite bounds in ``facts`` (and its value set, if any) are cut points
    too, so pruning is exact: a cell is kept only if some value the var can
    hold lies in it -- not below its lowest or above its highest value, not
    an interval without a whole number for a whole var, and only a listed
    value for a var no ``inc`` changes. Low to high.
    """
    cuts = set(thresholds)
    cuts.update(b for b in (facts.low, facts.high) if math.isfinite(b))
    if facts.values is not None:
        cuts.update(facts.values)
    points = sorted(cuts)
    bounds = [-math.inf, *points, math.inf]
    every = [Cell(bounds[i], bounds[i + 1]) for i in range(len(points) + 1)]
    every += [Cell(p, p) for p in points]
    return tuple(sorted(c for c in every if _inhabited(c, facts)))


# --------------------------------------------------------------------------- #
# Valuations and the enumerator
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Exclusive:
    """An exclusive group as the enumerator sees it: at most one member is set.

    With ``exactly_one``, exactly one is, always. ``members`` are keys (flags
    or items).
    """

    members: tuple[Key, ...]
    exactly_one: bool = False


@dataclass(frozen=True)
class Valuation:
    """A value for each of a set of keys: the bits set, and a cell per var."""

    bits: frozenset[Key]
    cells: Mapping[str, Cell] = field(default_factory=dict)


def bit_dimensions(
    keys: Iterable[Key],
    groups: Sequence[Exclusive] = (),
    unset: frozenset[Key] = frozenset(),
) -> list[tuple[frozenset[Key], ...]]:
    """The independent choices the bits ``keys`` allow, each a tuple of options.

    An ungrouped bit is (unset, set). The members of one group that are among
    ``keys`` are one choice: none of them, or each one alone -- and "none" is
    left out only for an ``exactly_one`` group *all* of whose members are
    among ``keys``, since "exactly one of G" says nothing beyond "at most one"
    about a proper subset of G. A key in ``unset`` (one nothing ever sets,
    see :func:`never_set`) is always unset. Keys sorted by kind then name;
    options with the fewest bits set first.
    """
    wanted = sorted(set(keys))
    owner = {member: group for group in groups for member in group.members}
    dims: list[tuple[frozenset[Key], ...]] = []
    claimed: set[Key] = set()
    for key in wanted:
        if key in claimed:
            continue
        group = owner.get(key)
        if group is None:
            on = () if key in unset else (frozenset({key}),)
            dims.append((frozenset(), *on))
            continue
        members = [m for m in wanted if owner.get(m) is group]
        claimed.update(members)
        alone = [frozenset({m}) for m in members if m not in unset]
        whole_group = group.exactly_one and set(members) == set(group.members)
        dims.append(tuple(alone if whole_group else [frozenset(), *alone]))
    return dims


def count_valuations(
    keys: Iterable[Key],
    var_cells: Mapping[str, Sequence[Cell]],
    groups: Sequence[Exclusive] = (),
    unset: frozenset[Key] = frozenset(),
) -> int:
    """How many valuations :func:`valuations` would yield, without yielding them."""
    total = math.prod(len(dim) for dim in bit_dimensions(keys, groups, unset))
    return total * math.prod(len(options) for options in var_cells.values())


def valuations(
    keys: Iterable[Key],
    var_cells: Mapping[str, Sequence[Cell]],
    groups: Sequence[Exclusive] = (),
    unset: frozenset[Key] = frozenset(),
) -> Iterator[Valuation]:
    """Every valuation of the bits ``keys`` and the vars in ``var_cells``.

    Grouped bits are enumerated jointly (:func:`bit_dimensions`); each var
    takes each of its cells. The order is fixed -- bits slowest, the fewest
    set first; cells low to high -- so a caller reporting the first valuation
    that fails reports the same one every time.
    """
    dims = bit_dimensions(keys, groups, unset)
    names = sorted(var_cells)
    for picked in itertools.product(*dims):
        bits = frozenset(itertools.chain.from_iterable(picked))
        for chosen in itertools.product(*(var_cells[n] for n in names)):
            yield Valuation(bits, dict(zip(names, chosen, strict=True)))


def never_set(story: Story) -> frozenset[Key]:
    """Flags nothing ever sets and items nothing ever grants: always off.

    The bit counterpart of :class:`VarFacts`: a flag that is not set from the
    start and that no effect sets true (an item not held from the start and
    that no effect adds) is unset in every state of every play. Only names
    the story mentions somewhere are listed.
    """
    flags = set(story.initial.flags)
    items = set(story.initial.items)
    named: set[Key] = set()
    for scene in story.scenes.values():
        for choice in scene.choices:
            for gate in choice.gates:
                named |= condition_keys(gate)
            if choice.effect is not None:
                flags.update(n for n, on in choice.effect.set_flags if on)
                items.update(choice.effect.add_items)
    for group in story.groups:
        named |= {(FLAG, f) for f in group.flags} | {(ITEM, i) for i in group.items}
    return frozenset(
        key
        for key in named
        if (key[0] == FLAG and key[1] not in flags)
        or (key[0] == ITEM and key[1] not in items)
    )


def exclusives(story: Story) -> tuple[Exclusive, ...]:
    """``story``'s declared groups, as the enumerator takes them."""
    return tuple(
        Exclusive(
            tuple((FLAG, f) for f in group.flags)
            + tuple((ITEM, i) for i in group.items),
            group.exactly_one,
        )
        for group in story.groups
    )


def condition_cells(
    conditions: Iterable[Condition | None], facts: Mapping[str, VarFacts]
) -> dict[str, tuple[Cell, ...]]:
    """The cells of every var ``conditions`` compare, cut at their thresholds.

    ``facts`` (from :func:`var_facts`) prune them; a var missing from it is
    one nothing writes.
    """
    thresholds: dict[str, set[float]] = {}
    for condition in conditions:
        if condition is not None:
            for check in condition.var_checks:
                thresholds.setdefault(check.name, set()).add(check.value)
    return {
        name: cells(values, facts.get(name, VarFacts()))
        for name, values in thresholds.items()
    }


def condition_keys(condition: Condition | None) -> set[Key]:
    """The bits ``condition`` reads: its flags and items, counted ones included."""
    if condition is None:
        return set()
    return {(FLAG, n) for n in condition.read_flags()} | {
        (ITEM, n) for n in condition.read_items()
    }


def _counted(check: CountCheck, bits: frozenset[Key]) -> int:
    """How many of ``check``'s names are set or held (a repeat counts twice)."""
    return sum((FLAG, f) in bits for f in check.flags) + sum(
        (ITEM, i) in bits for i in check.items
    )


def holds(condition: Condition | None, valuation: Valuation) -> bool:
    """Whether ``condition`` passes in every state matching ``valuation``.

    The condition grammar on a valuation: bit tests on ``bits``, each var
    comparison decided on its cell (:meth:`Cell.holds`). Every var the
    condition compares must have a cell in ``valuation``.
    """
    if condition is None:
        return True
    bits = valuation.bits
    count = condition.count
    return (
        all((FLAG, f) in bits for f in condition.all_flags)
        and (
            not condition.any_flags
            or any((FLAG, f) in bits for f in condition.any_flags)
        )
        and not any((FLAG, f) in bits for f in condition.none_flags)
        and all((ITEM, i) in bits for i in condition.items)
        and all(
            valuation.cells[c.name].holds(c.op, c.value) for c in condition.var_checks
        )
        and (
            count is None
            or all(compare(op, _counted(count, bits), v) for op, v in count.ops)
        )
    )


def apply_bits(effect: Effect | None, bits: frozenset[Key]) -> frozenset[Key]:
    """The bits after ``effect``, applied as the engine does.

    Flags in order (the last write to a name wins); then items added; then
    items removed.
    """
    if effect is None:
        return bits
    out = set(bits)
    for name, value in effect.set_flags:
        if value:
            out.add((FLAG, name))
        else:
            out.discard((FLAG, name))
    out.update((ITEM, i) for i in effect.add_items)
    out.difference_update((ITEM, i) for i in effect.remove_items)
    return frozenset(out)


def _bit_sentence(key: Key, on: bool) -> str:
    kind, name = key
    if kind == FLAG:
        return f"{name!r} is {'set' if on else 'unset'}"
    if kind == ITEM:
        return f"item {name!r} is {'held' if on else 'not held'}"
    scene, index = name.rsplit("#", 1)
    return f"{scene!r} choice {index} has {'been' if on else 'not been'} taken"


def _bit_value(key: Key, on: bool) -> str:
    kind = key[0]
    if kind == FLAG:
        return "set" if on else "unset"
    if kind == ITEM:
        return "held" if on else "not held"
    return "taken" if on else "not taken"


def describe_valuation(valuation: Valuation, keys: Iterable[Key]) -> str:
    """``'met' is set, item 'coin' is not held and gold is below 2 (e.g. 1)``.

    Every bit of ``keys`` (set or not) and every var with a cell, in a fixed
    order; ``""`` when there is nothing to name.
    """
    parts = [_bit_sentence(key, key in valuation.bits) for key in sorted(set(keys))]
    parts += [valuation.cells[name].describe(name) for name in sorted(valuation.cells)]
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def state_pairs(
    valuation: Valuation, keys: Iterable[Key]
) -> tuple[tuple[str, str], ...]:
    """The same valuation as data: ``(("flag met", "set"), ("var gold", "2"))``."""
    bits = tuple(
        (f"{key[0]} {key[1]}", _bit_value(key, key in valuation.bits))
        for key in sorted(set(keys))
    )
    return bits + tuple(
        (f"var {name}", valuation.cells[name].text())
        for name in sorted(valuation.cells)
    )
