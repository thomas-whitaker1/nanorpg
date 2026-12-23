"""Regions: the declared sub-graphs ``regions`` mode proves one at a time.

A region is declared on its entry scene (``"region": {...}``, see
:class:`~nanorpg.engine.models.Region`); its id is the entry's id. Its
**members** are computed, never declared: the entry, and every scene reachable
from it in the static graph without passing one of its exits. So every
``goto`` of a member lands on a member or on an exit.

This module is the region's *static* half -- everything decided without a
walk, which is why it also runs in ``--validate``:

- **what it reads** (:func:`live_at_entry`): the keys some path from the
  entry reads before overwriting them -- the walk's liveness fixpoint on the
  region's sub-graph, where a constant write (every flag or item write, a
  var ``set``) kills. A key read inside but not declared in ``reads`` is an
  error, and the region is not walked: a dependency is never ignored.
- **how it is entered**: every way in must be through the entry
  (``region-side-entry``), and every way in must guarantee its ``assume``
  (``region-assume-unmet``), decided exactly for each choice leading in.
- **what it is checked from** (:func:`arrivals`): every valuation of the
  keys live at the entry that the invariants and ``assume`` allow -- each
  bit both ways, grouped members jointly, and for a var one value per class
  of values that behave alike inside the region. A var the region changes
  needs whole numbers and bounds (``region-var-unbounded``); too many arrival
  states is ``region-too-wide``.

The walk from those arrivals lives in :mod:`.region_walk`.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace

from nanorpg.engine.analysis.domains import (
    FLAG,
    ITEM,
    LINT_CAP,
    ONCE,
    Cell,
    Exclusive,
    Key,
    Valuation,
    VarFacts,
    apply_bits,
    cells,
    condition_keys,
    count_valuations,
    describe_valuation,
    exclusives,
    holds,
    never_set,
    number,
    state_pairs,
    valuations,
    var_facts,
)
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.analysis.walk import (
    bottom_class_inclusive,
    live_fixpoint,
    top_class_inclusive,
)
from nanorpg.engine.models import Choice, Condition, Effect, Region, Story, VarCheck
from nanorpg.engine.state import (
    GameState,
    choice_key,
    compare,
    evaluate,
    start_state,
)

__all__ = [
    "REGION_STARTS_CAP",
    "REGION_STARTS_NOTE",
    "Arrival",
    "RegionStatics",
    "arrival_bits",
    "declared_regions",
    "live_at_entry",
    "members",
    "region_scenes",
    "region_statics",
    "static_findings",
]

#: The most arrival states a region may be checked from.
REGION_STARTS_CAP = 65_536
#: Above this many arrival states, the report notes the region as wide.
REGION_STARTS_NOTE = 4_096
#: Beyond this magnitude a float no longer holds every whole number exactly,
#: so shifting an interval by an ``inc`` is refused rather than trusted.
_EXACT = 2.0**52


def declared_regions(story: Story) -> dict[str, Region]:
    """Every region ``story`` declares, by entry scene id, in id order."""
    return {
        scene_id: region
        for scene_id in sorted(story.scenes)
        if (region := story.scenes[scene_id].region) is not None
    }


def members(story: Story, entry: str) -> frozenset[str]:
    """The scenes of the region entered at ``entry``.

    The least set holding ``entry`` and, for each member, every ``goto`` of
    its choices that is not an exit or an ending. A ``goto`` naming no scene
    (a draft in progress) leads nowhere.

    An ending is left out because it cannot strand a player and reads
    nothing: a region's choice into one leaves the region there, as by an
    exit. So an ending shared by several regions (or reached from outside)
    is no side entry, and no region's walk calls it dead -- that is left to
    the witness pass, which sees every way in.
    """
    region = story.scenes[entry].region
    exits = set(region.exits) if region is not None else set()
    found = {entry}
    stack = [entry]
    while stack:
        for choice in story.scenes[stack.pop()].choices:
            goto = choice.goto
            if (
                goto in story.scenes
                and story.scenes[goto].choices
                and goto not in exits
                and goto not in found
            ):
                found.add(goto)
                stack.append(goto)
    return frozenset(found)


def region_scenes(story: Story) -> frozenset[str]:
    """Every scene that is a member of some declared region."""
    return frozenset().union(*(members(story, e) for e in declared_regions(story)))


def _reachable(story: Story) -> frozenset[str]:
    """Scenes some chain of gotos from the start reaches (dangling ones skipped)."""
    seen: set[str] = set()
    stack = [story.start] if story.start in story.scenes else []
    while stack:
        scene_id = stack.pop()
        if scene_id not in seen:
            seen.add(scene_id)
            stack.extend(
                c.goto for c in story.scenes[scene_id].choices if c.goto in story.scenes
            )
    return frozenset(seen)


# --------------------------------------------------------------------------- #
# What a region reads on arrival
# --------------------------------------------------------------------------- #

#: A key a region can read: a bit (flag, item, once) or ``("var", name)``.
_VAR = "var"


def _reads(choice: Choice, scene_id: str, index: int) -> set[Key]:
    """Every key ``choice`` reads to decide whether it is offered."""
    keys: set[Key] = set()
    for gate in choice.gates:
        keys |= condition_keys(gate)
        keys |= {(_VAR, name) for name in gate.read_vars()}
    if choice.once:
        keys.add((ONCE, choice_key(scene_id, index)))
    return keys


def _kills(effect: Effect | None) -> set[Key]:
    """Every key ``effect`` overwrites with a constant: no prior value survives."""
    if effect is None:
        return set()
    return (
        {(FLAG, name) for name, _value in effect.set_flags}
        | {(ITEM, i) for i in (*effect.add_items, *effect.remove_items)}
        | {(_VAR, op.name) for op in effect.var_ops if op.op == "set"}
    )


@dataclass(frozen=True)
class LiveReads:
    """What a region reads on arrival, and the first place each is read."""

    keys: frozenset[Key]
    first_reader: Mapping[Key, tuple[str, int]] = field(default_factory=dict)

    @property
    def bits(self) -> frozenset[Key]:
        return frozenset(k for k in self.keys if k[0] != _VAR)

    @property
    def vars(self) -> frozenset[str]:
        return frozenset(k[1] for k in self.keys if k[0] == _VAR)


def live_at_entry(story: Story, entry: str, inside: frozenset[str]) -> LiveReads:
    """The keys some path from ``entry`` reads before overwriting them.

    The liveness fixpoint (:func:`~.walk.live_fixpoint`) on the region's
    sub-graph: ``inside`` (its members) read what their choices' ``if``,
    ``when`` and ``once`` read; anything else (an exit) reads nothing and
    ends the path. A flag or item write and a var ``set`` kill; an ``inc``
    reads the old value, so it does not. ``first_reader`` names, for each
    live key, the nearest member choice that reads it along a path that does
    not kill it first.
    """
    order = sorted(inside)
    index = {sid: i for i, sid in enumerate(order)}
    universe: dict[Key, int] = {}

    def mask(keys: Iterable[Key]) -> int:
        bits = 0
        for key in keys:
            bits |= 1 << universe.setdefault(key, len(universe))
        return bits

    reads = [0] * len(order)
    edges: list[tuple[int, int, int]] = []
    for here, scene_id in enumerate(order):
        for i, choice in enumerate(story.scenes[scene_id].choices):
            reads[here] |= mask(_reads(choice, scene_id, i))
            if choice.goto in index:
                edges.append((here, index[choice.goto], mask(_kills(choice.effect))))
    live = live_fixpoint(reads, edges)[index[entry]]
    keys = frozenset(k for k, bit in universe.items() if live >> bit & 1)
    return LiveReads(keys, _first_readers(story, entry, inside, keys))


def _first_readers(
    story: Story, entry: str, inside: frozenset[str], keys: frozenset[Key]
) -> dict[Key, tuple[str, int]]:
    """For each live key, a member choice reading it on an unkilled path."""
    found: dict[Key, tuple[str, int]] = {}
    for key in sorted(keys):
        seen = {entry}
        queue = [entry]
        while key not in found:
            scene_id = queue.pop(0)
            for i, choice in enumerate(story.scenes[scene_id].choices):
                if key in _reads(choice, scene_id, i):
                    found[key] = (scene_id, i)
                    break
                goto = choice.goto
                if (
                    goto in inside
                    and goto not in seen
                    and key not in _kills(choice.effect)
                ):
                    seen.add(goto)
                    queue.append(goto)
    return found


def _key_name(key: Key) -> str:
    kind, name = key
    return f"{kind} {name!r}"


def _reads_value(live: LiveReads) -> str:
    """The ``reads`` object a region should declare, as JSON to paste."""
    out: dict[str, list[str]] = {}
    for kind, plural in ((FLAG, "flags"), (ITEM, "items"), (_VAR, "vars")):
        names = sorted(name for k, name in live.keys if k == kind)
        if names:
            out[plural] = names
    return json.dumps(out)


def _declared(region: Region) -> set[Key]:
    return (
        {(FLAG, n) for n in region.reads_flags}
        | {(ITEM, n) for n in region.reads_items}
        | {(_VAR, n) for n in region.reads_vars}
    )


# --------------------------------------------------------------------------- #
# Arrivals: the states a region is checked from
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Arrival:
    """One state a region's walk starts from: bits set, and var values.

    ``values`` maps a var to the number the walk starts it at; ``shown``
    says what that number stands for (``3``, ``3 or more``, ``between 2 and
    4 (e.g. 3)``).
    """

    bits: frozenset[Key]
    values: Mapping[str, float] = field(default_factory=dict)
    shown: Mapping[str, str] = field(default_factory=dict)

    def describe(self, keys: Iterable[Key]) -> str:
        """``b_rot is 3 and 'shut' is unset``; ``""`` when it names nothing."""
        bits = describe_valuation(Valuation(self.bits), keys)
        parts = [bits] if bits else []
        parts += [f"{name} is {self.shown[name]}" for name in sorted(self.values)]
        return (
            ", ".join(parts[:-1]) + " and " + parts[-1]
            if len(parts) > 1
            else "".join(parts)
        )

    def state(self, keys: Iterable[Key]) -> tuple[tuple[str, str], ...]:
        """The same arrival as ``(what, value)`` pairs."""
        bits = state_pairs(Valuation(self.bits), keys)
        return bits + tuple((f"var {n}", self.shown[n]) for n in sorted(self.values))


@dataclass(frozen=True)
class _VarDomain:
    """A live var's arrival values, or why there are none to list."""

    options: tuple[tuple[float, str], ...] = ()
    count: int = 0
    problem: str | None = None


def _whole_numbers(allowed: Iterable[Cell]) -> Iterator[int | float]:
    """Every whole number in ``allowed`` (each cell bounded), low to high."""
    for cell in allowed:
        if cell.point:
            yield cell.low
        else:
            yield from range(math.floor(cell.low) + 1, math.ceil(cell.high))


def _counted(allowed: Iterable[Cell]) -> int:
    return sum(
        1 if c.point else math.ceil(c.high) - math.floor(c.low) - 1 for c in allowed
    )


def _var_domain(
    name: str,
    thresholds: Mapping[float, set[str]],
    assume: Sequence[VarCheck],
    steps: Sequence[float],
    facts: VarFacts,
) -> _VarDomain:
    """The values a live var arrives with, one per class that behaves alike.

    ``thresholds`` are what the region compares it with (and the operators
    used there); ``assume`` the region's checks on it; ``steps`` every
    non-zero ``inc`` on it inside the region.
    """
    cuts = sorted(thresholds)
    fine = cells([*cuts, *(c.value for c in assume)], facts)
    allowed = [c for c in fine if all(c.holds(a.op, a.value) for a in assume)]
    up = any(d > 0 for d in steps)
    down = any(d < 0 for d in steps)
    if not up and not down:
        # Nothing inside does arithmetic on it: values in one cell of the
        # region's own thresholds behave alike, so one stands for all.
        classes: dict[Cell, list[Cell]] = {}
        for cell in allowed:
            classes.setdefault(_enclosing(cell, cuts), []).append(cell)
        options = tuple(
            # A class with one possible value is shown as that value.
            (inside[0].low, number(inside[0].low))
            if len(inside) == 1 and inside[0].point
            else (inside[0].sample(), enclosing.text(inside[0].sample()))
            for enclosing, inside in classes.items()
        )
        return _VarDomain(options, len(options))
    if not facts.whole:
        return _VarDomain(
            problem=f"changes var {name!r} inside, but {name!r} is not always a "
            "whole number, so its arrival values cannot be listed. Keep it whole "
            "(a whole starting value, whole inc and set operands), or set it on "
            "the way in"
        )
    top, bottom = cuts[-1], cuts[0]
    if up and not down:
        inclusive = top_class_inclusive(thresholds[top])
        above = [c for c in allowed if _beyond(c.low, top, inclusive or not c.point)]
        below = [c for c in allowed if c not in above]
        if any(c.low == -math.inf for c in below):
            return _VarDomain(problem=_bound(name, "below", "gte"))
        tail = f"{number(top)} or more" if inclusive else f"above {number(top)}"
        saturated = [(math.inf, tail)] if above else []
        return _listed(below, saturated, prepend=False)
    if down and not up:
        inclusive = bottom_class_inclusive(thresholds[bottom])
        under = [
            c for c in allowed if _beyond(-c.high, -bottom, inclusive or not c.point)
        ]
        over = [c for c in allowed if c not in under]
        if any(c.high == math.inf for c in over):
            return _VarDomain(problem=_bound(name, "above", "lte"))
        tail = f"{number(bottom)} or less" if inclusive else f"below {number(bottom)}"
        saturated = [(-math.inf, tail)] if under else []
        return _listed(over, saturated, prepend=True)
    if any(c.low == -math.inf for c in allowed):
        return _VarDomain(problem=_bound(name, "below", "gte"))
    if any(c.high == math.inf for c in allowed):
        return _VarDomain(problem=_bound(name, "above", "lte"))
    return _listed(allowed, [], prepend=False)


def _same_class(
    value: float,
    option: float,
    thresholds: Mapping[float, set[str]],
    steps: Sequence[float],
) -> bool:
    """Whether a var at ``value`` arrives in the class ``option`` stands for
    (see :func:`_var_domain`, whose classes this mirrors)."""
    cuts = sorted(thresholds)
    if not steps:
        return _enclosing(Cell(value, value), cuts) == _enclosing(
            Cell(option, option), cuts
        )
    if option == math.inf:
        top = cuts[-1]
        return _beyond(value, top, top_class_inclusive(thresholds[top]))
    if option == -math.inf:
        bottom = cuts[0]
        return _beyond(-value, -bottom, bottom_class_inclusive(thresholds[bottom]))
    return value == option


def _enclosing(cell: Cell, cuts: Sequence[float]) -> Cell:
    """The cell of ``cuts`` alone that ``cell`` lies in."""
    if cell.point and cell.low in cuts:
        return cell
    low = max((t for t in cuts if t <= cell.low), default=-math.inf)
    high = min((t for t in cuts if t >= cell.high), default=math.inf)
    return Cell(low, high)


def _beyond(end: float, boundary: float, closed: bool) -> bool:
    """Whether ``end`` is past ``boundary`` -- or at it, when ``closed``."""
    return end > boundary or (closed and end == boundary)


def _listed(
    cells_: Sequence[Cell], saturated: list[tuple[float, str]], *, prepend: bool
) -> _VarDomain:
    """Every whole number in ``cells_``, plus the saturated class if any."""
    count = _counted(cells_) + len(saturated)
    if count > REGION_STARTS_CAP:
        return _VarDomain(count=count)
    listed = [(v, number(v)) for v in _whole_numbers(cells_)]
    return _VarDomain(
        tuple(saturated + listed if prepend else listed + saturated), count
    )


def _bound(name: str, side: str, op: str) -> str:
    example = json.dumps({"vars": {name: {op: 0}}})
    return (
        f"changes var {name!r} inside, and nothing bounds it {side} on arrival, "
        f"so its arrival values cannot be listed. Bound it in the region's "
        f'"assume" (e.g. add {example[1:-1]}); every way in must then guarantee '
        "it"
    )


def _thresholds(
    story: Story, inside: Iterable[str]
) -> dict[str, dict[float, set[str]]]:
    """Every var check in the members' conditions: var -> threshold -> ops."""
    found: dict[str, dict[float, set[str]]] = {}
    for scene_id in inside:
        for choice in story.scenes[scene_id].choices:
            for gate in choice.gates:
                for check in gate.var_checks:
                    at = found.setdefault(check.name, {})
                    at.setdefault(check.value, set()).add(check.op)
    return found


def _steps(story: Story, inside: Iterable[str]) -> dict[str, list[float]]:
    """Every non-zero ``inc`` in the members' effects, per var."""
    found: dict[str, list[float]] = {}
    for scene_id in inside:
        for choice in story.scenes[scene_id].choices:
            if choice.effect is not None:
                for op in choice.effect.var_ops:
                    if op.op == "inc" and op.value != 0:
                        found.setdefault(op.name, []).append(op.value)
    return found


def _bits_only(condition: Condition | None) -> Condition | None:
    """``condition`` without its var checks (its bit part)."""
    return None if condition is None else replace(condition, var_checks=())


def arrival_bits(
    live: Iterable[Key],
    assume: Condition | None,
    groups: Sequence[Exclusive],
    unset: frozenset[Key],
) -> tuple[frozenset[Key], ...] | int:
    """The values the bits ``live`` can arrive with, given ``assume``.

    ``assume`` may name bits the region never reads; those are not part of
    an arrival, but they still constrain it -- ``"any": [a, b]`` with only
    ``a`` read allows arriving with ``a`` unset, when ``b`` is set. So every
    valuation of the live bits *and* the assume's bits is enumerated (groups
    and bits nothing sets included), kept when the assume's bit part holds,
    and projected onto the live bits: an arrival is allowed when *some*
    value of the unread bits satisfies the assume. Distinct projections, in
    the enumerator's order; or, past :data:`REGION_STARTS_CAP` valuations,
    how many.
    """
    reads = frozenset(live)
    keys = reads | condition_keys(assume)
    total = count_valuations(keys, {}, groups, unset)
    if total > REGION_STARTS_CAP:
        return total
    part = _bits_only(assume)
    found: dict[frozenset[Key], None] = {}
    for valuation in valuations(keys, {}, groups, unset):
        if holds(part, valuation):
            found.setdefault(valuation.bits & reads, None)
    return tuple(found)


# --------------------------------------------------------------------------- #
# The statics of one region
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RegionStatics:
    """Everything decided about one region without walking it.

    ``proof_void`` is true when an error means the region cannot be proved
    (it is then not walked). ``starts`` is the number of arrival states, and
    ``arrivals`` yields them (only meaningful when the region is walkable).
    ``entered`` is false when nothing outside leads in: the region is then
    checked from the story's starting state alone (if it starts there) or
    from nothing at all.
    """

    entry: str
    region: Region
    inside: frozenset[str]
    live: LiveReads
    findings: tuple[Finding, ...]
    starts: int
    entered: bool
    domains: Mapping[str, tuple[tuple[float, str], ...]] = field(default_factory=dict)
    bits: tuple[frozenset[Key], ...] = ()

    @property
    def proof_void(self) -> bool:
        return any(f.severity is Severity.ERROR for f in self.findings)

    def arrival_of(self, story: Story, state: GameState) -> int | None:
        """The number (in :meth:`arrivals`' order) of the arrival state that
        ``state``, standing at the entry, belongs to -- None for one the
        region does not list (an arrival its ``assume`` rules out)."""
        if not self.entered:
            return 0 if self.starts else None
        held = {
            *((FLAG, name) for name in state.flags),
            *((ITEM, name) for name in state.inventory),
            *((ONCE, key) for key in state.consumed),
        }
        projected = frozenset(key for key in self.live.bits if key in held)
        if projected not in self.bits:
            return None
        index = self.bits.index(projected)
        thresholds = _thresholds(story, self.inside)
        steps = _steps(story, self.inside)
        for name in sorted(self.domains):
            options = self.domains[name]
            value = state.vars.get(name, 0)
            matches = [
                number
                for number, (option, _shown) in enumerate(options)
                if _same_class(value, option, thresholds[name], steps.get(name, []))
            ]
            if not matches:
                return None
            index = index * len(options) + matches[0]
        return index

    def arrivals(self, story: Story) -> Iterator[Arrival]:
        """Every arrival state, bits slowest, in a fixed order."""
        if not self.entered:
            if self.entry == story.start:
                yield _initial_arrival(story, self.live)
            return
        names = sorted(self.domains)
        for bits in self.bits:
            for chosen in itertools.product(*(self.domains[n] for n in names)):
                yield Arrival(
                    bits,
                    {n: v for n, (v, _t) in zip(names, chosen, strict=True)},
                    {n: t for n, (_v, t) in zip(names, chosen, strict=True)},
                )

    def played_values(self, story: Story, arrival: Arrival) -> dict[str, float]:
        """``arrival``'s var values as numbers a player can hold.

        A saturated class (``4 or more``) is carried as an infinity, which the
        walks read as "this far or past it"; play needs a real number, so each
        becomes the class's nearest whole value (the region changes such a var
        inside, so it is whole): its boundary, or the next whole number past a
        boundary the class leaves out (``above 2.5`` plays as 3).
        """
        values = dict(arrival.values)
        thresholds = _thresholds(story, self.inside)
        for name, value in values.items():
            if math.isfinite(value):
                continue
            at = thresholds[name]
            if value > 0:
                top = max(at)
                inclusive = top_class_inclusive(at[top])
                values[name] = math.ceil(top) if inclusive else math.floor(top) + 1
            else:
                bottom = min(at)
                inclusive = bottom_class_inclusive(at[bottom])
                values[name] = (
                    math.floor(bottom) if inclusive else math.ceil(bottom) - 1
                )
        return values


def _initial_arrival(story: Story, live: LiveReads) -> Arrival:
    """The story's starting state, as the one arrival of an unentered region."""
    start = {(FLAG, f) for f in story.initial.flags} | {
        (ITEM, i) for i in story.initial.items
    }
    initial = dict(story.initial.vars)
    values = {name: initial.get(name, 0) for name in live.vars}
    return Arrival(
        frozenset(start & live.bits),
        values,
        {name: number(v) for name, v in values.items()},
    )


@dataclass
class _Context:
    """What every region of one story shares."""

    story: Story
    facts: dict[str, VarFacts]
    groups: tuple[Exclusive, ...]
    unset: frozenset[Key]
    #: For each scene, every choice of a reachable scene leading to it, as
    #: ``(scene id, index, choice)`` in id order: the ways in to check.
    into: dict[str, list[tuple[str, int, Choice]]]


def _context(story: Story) -> _Context:
    into: dict[str, list[tuple[str, int, Choice]]] = {}
    for sid in sorted(_reachable(story)):
        for i, choice in enumerate(story.scenes[sid].choices):
            into.setdefault(choice.goto, []).append((sid, i, choice))
    return _Context(story, var_facts(story), exclusives(story), never_set(story), into)


def _analyze(ctx: _Context, entry: str, region: Region) -> RegionStatics:
    story = ctx.story
    inside = members(story, entry)
    live = live_at_entry(story, entry, inside)
    findings: list[Finding] = []
    findings += _side_entries(ctx, entry, inside)
    findings += _read_contract(entry, region, live, _constant(ctx, live))
    findings += _unreached_exits(story, entry, region, inside)
    edges = [way for way in ctx.into.get(entry, []) if way[0] not in inside]
    if region.assume is not None:
        findings += _assume_at_start(story, entry, region.assume)
        for sid, i, choice in edges:
            findings += _discharge(ctx, entry, region.assume, sid, i, choice)
    if not edges:
        starts = 1 if entry == story.start else 0
        return RegionStatics(
            entry, region, inside, live, tuple(findings), starts, False
        )
    assume = region.assume or Condition()
    bits = arrival_bits(live.bits, region.assume, ctx.groups, ctx.unset)
    thresholds = _thresholds(story, inside)
    steps = _steps(story, inside)
    domains: dict[str, tuple[tuple[float, str], ...]] = {}
    width = bits if isinstance(bits, int) else len(bits)
    for name in sorted(live.vars):
        domain = _var_domain(
            name,
            thresholds[name],
            [c for c in assume.var_checks if c.name == name],
            steps.get(name, []),
            ctx.facts.get(name, VarFacts()),
        )
        if domain.problem is not None:
            findings.append(
                Finding(
                    Severity.ERROR,
                    f"region {entry!r} {domain.problem}.",
                    code="region-var-unbounded",
                    scene=entry,
                )
            )
            continue
        domains[name] = domain.options
        width *= domain.count
    if width > REGION_STARTS_CAP:
        findings.append(
            Finding(
                Severity.ERROR,
                f"region {entry!r} would be checked from {width} arrival states "
                f"(more than {REGION_STARTS_CAP}): it reads too much on arrival "
                'to check as one unit. Narrow its "assume", declare a group, or '
                "set scratch state on the way in so it is not read on arrival.",
                code="region-too-wide",
                scene=entry,
            )
        )
    return RegionStatics(
        entry,
        region,
        inside,
        live,
        tuple(findings),
        width,
        True,
        domains,
        () if isinstance(bits, int) else bits,
    )


def _side_entries(ctx: _Context, entry: str, inside: frozenset[str]) -> list[Finding]:
    story = ctx.story
    findings: list[Finding] = []
    if story.start in inside and story.start != entry:
        findings.append(
            Finding(
                Severity.ERROR,
                f"the story starts at {story.start!r}, inside region {entry!r} but "
                f"not at its entry. Start at {entry!r}, or end the region before "
                f'{story.start!r} (add it to the region\'s "exits").',
                code="region-side-entry",
                scene=story.start,
            )
        )
    ways = sorted(
        way
        for member in inside - {entry}
        for way in ctx.into.get(member, [])
        if way[0] not in inside
    )
    for sid, i, choice in ways:
        findings.append(
            Finding(
                Severity.ERROR,
                f"scene {sid!r} choice {i} leads into region {entry!r} at "
                f"{choice.goto!r}, not at its entry: every way in must go "
                f"through {entry!r}. Lead it to {entry!r}, or end the "
                f"region before {choice.goto!r} (add it to the region's "
                '"exits").',
                code="region-side-entry",
                scene=sid,
                choice=i,
            )
        )
    return findings


def _constant(ctx: _Context, live: LiveReads) -> set[Key]:
    """The live keys that hold one value in every state of every play."""
    return {k for k in live.keys if k in ctx.unset} | {
        (_VAR, name)
        for name in live.vars
        if (values := ctx.facts.get(name, VarFacts()).values) is not None
        and len(values) == 1
    }


def _read_contract(
    entry: str, region: Region, live: LiveReads, constant: set[Key]
) -> list[Finding]:
    """``reads`` must list what the region reads on arrival.

    A key that can only hold one value (a flag nothing sets, a var nothing
    writes) cannot change anything, so it need not be declared.
    """
    declared = _declared(region)
    wanted = {k for k in live.keys if k[0] != ONCE} - constant
    fix = f'Set its "reads" to {_reads_value(live)}.'
    findings = [
        Finding(
            Severity.ERROR,
            f"region {entry!r} depends on {_key_name(key)} on arrival (read by "
            f"{live.first_reader[key][0]!r} choice {live.first_reader[key][1]}) "
            f"but does not declare it. {fix}",
            code="region-undeclared-read",
            scene=entry,
        )
        for key in sorted(wanted - declared)
    ]
    findings += [
        Finding(
            Severity.WARNING,
            f'region {entry!r} declares {_key_name(key)} in "reads", but nothing '
            f"in the region reads it before it is overwritten. {fix}",
            code="region-unused-read",
            scene=entry,
        )
        for key in sorted(declared - wanted - constant)
    ]
    return findings


def _unreached_exits(
    story: Story, entry: str, region: Region, inside: frozenset[str]
) -> list[Finding]:
    leads = {c.goto for sid in inside for c in story.scenes[sid].choices}
    return [
        Finding(
            Severity.WARNING,
            f"region {entry!r} declares exit {exit_id!r}, but no scene in the "
            'region leads there. Remove it from "exits", or check its spelling.',
            code="region-exit-unreached",
            scene=entry,
        )
        for exit_id in region.exits
        if exit_id not in leads
    ]


def _assume_at_start(story: Story, entry: str, assume: Condition) -> list[Finding]:
    if entry != story.start or evaluate(assume, start_state(story)):
        return []
    return [
        Finding(
            Severity.ERROR,
            f'the story starts in region {entry!r} in a state its "assume" '
            "rules out. Change meta.json's 'initial', or loosen the region's "
            '"assume".',
            code="region-assume-unmet",
            scene=entry,
        )
    ]


# --------------------------------------------------------------------------- #
# Discharging assume at one way in
# --------------------------------------------------------------------------- #


def _discharge(
    ctx: _Context,
    entry: str,
    assume: Condition,
    scene_id: str,
    index: int,
    choice: Choice,
) -> list[Finding]:
    """Findings when ``choice`` can enter the region in a state ``assume`` excludes.

    For every valuation the invariants allow in which the choice is offered,
    the state after its effect must satisfy ``assume``. Bits are enumerated
    (grouped members jointly); each var ``assume`` checks is decided on its
    own, by interval arithmetic over the cells the choice's checks allow.
    """
    gates = choice.gates
    # Vars first: a var check the choice can never pass means it never fires.
    var_names = {c.name for g in gates for c in g.var_checks}
    var_names |= {c.name for c in assume.var_checks}
    var_cells: dict[str, tuple[Cell, ...]] = {}
    for name in sorted(var_names):
        mine = [c for g in gates for c in g.var_checks if c.name == name]
        ours = [c for c in assume.var_checks if c.name == name]
        shift = _shift(choice.effect, name)
        cuts = [c.value for c in mine]
        if shift is None:
            cuts += [c.value for c in ours]
        elif shift[0] == "inc":
            cuts += [c.value - shift[1] for c in ours]
        found = [
            cell
            for cell in cells(cuts, ctx.facts.get(name, VarFacts()))
            if all(cell.holds(c.op, c.value) for c in mine)
        ]
        if not found:
            return []
        var_cells[name] = tuple(found)
    keys = set().union(*(condition_keys(g) for g in gates)) | condition_keys(assume)
    bit_gates = [_bits_only(g) for g in gates]
    if count_valuations(keys, {}, ctx.groups, ctx.unset) > LINT_CAP:
        return [_unmet(scene_id, index, entry, "it reads too many keys to check")]
    fired = False
    for valuation in valuations(keys, {}, ctx.groups, ctx.unset):
        if not all(holds(g, valuation) for g in bit_gates):
            continue
        fired = True
        after = Valuation(apply_bits(choice.effect, valuation.bits))
        if not holds(_bits_only(assume), after):
            shown = describe_valuation(after, condition_keys(assume))
            return [_unmet(scene_id, index, entry, f"it can lead in when {shown}")]
    if not fired:
        return []
    for check_name in sorted({c.name for c in assume.var_checks}):
        ours = [c for c in assume.var_checks if c.name == check_name]
        facts = ctx.facts.get(check_name, VarFacts())
        why = _var_unmet(
            check_name, var_cells[check_name], ours, choice.effect, facts.whole
        )
        if why is not None:
            return [_unmet(scene_id, index, entry, why)]
    return []


def _unmet(scene_id: str, index: int, entry: str, why: str) -> Finding:
    return Finding(
        Severity.ERROR,
        f"scene {scene_id!r} choice {index} enters region {entry!r}, but {why}, "
        "which the region's "
        '"assume" rules out. Gate that choice so it cannot lead in like that '
        '(or set what "assume" needs in its effect), or loosen the region\'s '
        '"assume".',
        code="region-assume-unmet",
        scene=scene_id,
        choice=index,
    )


def _shift(effect: Effect | None, name: str) -> tuple[str, float] | None:
    """What ``effect`` does to var ``name``: ``("set", k)``, ``("inc", d)`` or nothing.

    Applied in order as the engine does: after a ``set`` the result is a
    constant (later incs folded in with the same float additions); incs alone
    shift the value.
    """
    if effect is None:
        return None
    ops = [op for op in effect.var_ops if op.name == name]
    if not ops:
        return None
    sets = [i for i, op in enumerate(ops) if op.op == "set"]
    if sets:
        value = ops[sets[-1]].value
        for op in ops[sets[-1] + 1 :]:
            value = value + op.value
        return ("set", value)
    total = 0.0
    for op in ops:
        total = total + op.value
    return ("inc", total)


def _var_unmet(
    name: str,
    pre: Sequence[Cell],
    ours: Sequence[VarCheck],
    effect: Effect | None,
    whole: bool,
) -> str | None:
    """Why some value in ``pre`` fails ``ours`` after ``effect``; ``None`` if none."""
    shift = _shift(effect, name)
    ops = [op.value for op in (effect.var_ops if effect else ()) if op.name == name]

    def passes(value: float) -> bool:
        return all(compare(c.op, value, c.value) for c in ours)

    if shift is not None and shift[0] == "set":
        if passes(shift[1]):
            return None
        return f"it sets {name} to {number(shift[1])}"
    for cell in pre:
        if shift is None:
            if not all(cell.holds(c.op, c.value) for c in ours):
                return f"it can lead in when {cell.describe(name)}"
            continue
        moved = _moved(cell, ops, whole)
        if moved is None:
            return f"it changes {name} by amounts too large to follow exactly"
        low, high = moved
        if not _all_pass(low, high, ours):
            return f"it can lead in from {cell.describe(name)}, adding to {name}"
    return None


def _moved(
    cell: Cell, steps: Sequence[float], whole: bool
) -> tuple[float, float] | None:
    """The closed hull of ``cell`` after adding ``steps`` in order, if exact enough.

    Float addition is monotone, so the values of ``cell`` land between its
    ends moved the same way; a whole var's open cell is first narrowed to the
    whole numbers in it. Refused (``None``) past 2**52, where a float stops
    holding every whole number.
    """
    ends = [e for e in (cell.low, cell.high) if math.isfinite(e)]
    if any(abs(v) >= _EXACT for v in (*ends, *steps)):
        return None
    low, high = cell.low, cell.high
    if whole and not cell.point:
        # Whole steps from a whole var's cell: its whole numbers only.
        low = low if low == -math.inf else math.floor(low) + 1
        high = high if high == math.inf else math.ceil(high) - 1
    for d in steps:
        low, high = low + d, high + d
    return low, high


def _all_pass(low: float, high: float, ours: Sequence[VarCheck]) -> bool:
    """Whether every value in the closed interval ``[low, high]`` passes ``ours``."""
    for end in (low, high):
        if math.isfinite(end) and not all(compare(c.op, end, c.value) for c in ours):
            return False
    if low == high:
        return True
    if any(low < c.value < high for c in ours):
        return False
    middle = Cell(low, high)
    return all(middle.holds(c.op, c.value) for c in ours)


# --------------------------------------------------------------------------- #
# The static check
# --------------------------------------------------------------------------- #


def region_statics(
    story: Story, only: Iterable[str] | None = None
) -> list[RegionStatics]:
    """The statics of every declared region (or of ``only`` those entries)."""
    regions = declared_regions(story)
    wanted = list(regions) if only is None else [e for e in only if e in regions]
    ctx = _context(story)
    return [_analyze(ctx, entry, regions[entry]) for entry in wanted]


def static_findings(story: Story) -> list[Finding]:
    """The region-* static findings of every region: ``regions`` mode only."""
    if story.check != "regions":
        return []
    return [f for statics in region_statics(story) for f in statics.findings]
