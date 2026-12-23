"""The shared state-space traversal that every structural check reads from.

This is the expensive half of ``nanorpg --check``: it walks the reachable state
space once -- following conditions and effects exactly as the play loop would --
and records raw observations into a :class:`WalkResult`. The checks in
:mod:`nanorpg.engine.analysis.checks` interpret those observations into findings;
they never traverse the graph themselves.

The walk dedups on a canonical state key, so it terminates for any finite state
space. A var incremented inside a loop is *not* finite; for that case the walk
stops at ``max_states`` and marks the result truncated, so a check never
certifies a story the walk did not finish exploring. Exact folds tame the
state space: drop vars no condition reads; saturate a var that only rises (or
only falls) to infinity once it is past every threshold it is compared with --
or already at the last one, when no condition there can tell the two apart
(see :class:`_VarAbstraction`); and forget, after each move, whatever no
condition reachable from the new scene can read (see
:meth:`Plan._fold_dead_state`).

To make each state cheap, the story is first *compiled* (:class:`Plan`): every
flag, item and one-time choice gets its own bit, so a whole state -- scene,
flags, inventory, consumed choices and an interned id for its folded var
values -- is one ``int``. That int is the state and its dedup key at once, so
nothing is cloned; a condition is a few mask tests and an effect is one
``(state & keep) | put``. Var gates and var effects are memoised per var-vector
id, so each is computed once per distinct set of values rather than per state.
States are numbered as they are discovered, so the breadth-first queue is the
list of states itself and each state's first parent is a flat array entry.

The int encoding alone is a bijection with the original key (scene, flag set,
inventory membership, folded vars, consumed set). The dead-state fold on top
of it is not: it deliberately maps states that differ only in unreadable
state to one int. Those states have identical futures, so every observation
-- reached scenes, dead ends, selectable choices, count totals, and (because
breadth-first discovery order is unchanged) the shortest routes -- matches a
walk over :class:`~nanorpg.engine.state.GameState`; only ``states_explored``
is smaller. ``benchmarks/reference_walk.py`` keeps that unfolded walk as the
oracle ``tests/test_walk_equivalence.py`` checks against.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, TypeVar

from nanorpg.engine.models import Choice, CountCheck, Story
from nanorpg.engine.state import choice_key, compare

__all__ = [
    "DEFAULT_MAX_STATES",
    "PROGRESS_EVERY",
    "Plan",
    "Trail",
    "WalkProgress",
    "WalkResult",
    "bottom_class_inclusive",
    "compile_plan",
    "live_fixpoint",
    "run_plan",
    "top_class_inclusive",
    "walk_states",
]

_T = TypeVar("_T")

#: Default ceiling on states explored before the walk gives up and marks the
#: result truncated. The compiled walk costs about 0.15 s per 100k states and
#: 100-200 bytes per state (measure with ``benchmarks/``), so 2M states is ~3 s
#: and ~250 MB on a typical story and, at worst (an unbounded var, where every
#: state interns a new var vector), ~2 s and ~400 MB -- the largest round
#: budget whose worst case still fits inside what the old 500k default cost.
#: That fully explores every bundled story (the largest, ``olympiad`` with an
#: expansion, is a few hundred thousand states) with ample headroom while still
#: bailing within seconds on an unbounded counter. A story that needs more
#: raises it via ``--max-states`` (or the ``max_states`` argument); cost is
#: roughly linear in time and memory.
DEFAULT_MAX_STATES: int = 2_000_000

#: How many states a walk expands between ``on_progress`` calls: about a tenth
#: of a second, so a caller throttling by time sees fresh numbers.
PROGRESS_EVERY: int = 65_536


@dataclass(frozen=True)
class WalkResult:
    """Raw observations from one traversal of the reachable state space.

    ``reachable`` is every scene visited in play; ``dead_ends`` is the subset
    reached in a state offering no choices (an ending if the scene has no
    authored choices, a soft-lock if it does); ``selectable`` is every
    ``(scene, choice index)`` pair that was offered somewhere. ``truncated`` is
    set when the walk hit ``max_states`` before exhausting the space, which makes
    "absence" findings (dead choices, ghosts) untrustworthy.
    ``states_explored`` counts *folded* states: states differing only in what
    no reachable condition reads count once, so it is a measure of cost, not
    of how many distinct situations play can produce.

    ``routes`` maps each dead-end scene to the shortest sequence of authored
    choice indices that reaches it from the start -- the walk is breadth-first,
    so the first arrival is the shortest. Replaying a route through the real
    loop lands there, which makes an ending (or a soft-lock) reproducible.

    ``count_totals`` maps each ``(scene, choice index)`` whose condition has a
    ``count`` to every total that count reached in a state arriving there --
    how a check tells "the count never gets high enough here" apart from any
    other reason a choice is shut.

    ``depth_sizes[d]`` is how many states were first found ``d`` choices from
    the start, for every depth the walk found completely (a truncated walk's
    partly-found last depth is left out). On truncation its tail is the
    frontier's growth: still rising means a bigger budget may never finish;
    falling means it probably will.

    ``origins`` is filled only by a walk from several start states
    (:func:`run_plan`): for each dead-end scene in ``routes``, which start
    its route begins at. ``trail`` is filled only when the walk was asked to
    ``trace``: the shortest route to every scene reached and every choice
    offered, not just to dead ends. ``stopped`` is set when the walk stopped
    early on reaching what it was asked to find (see :func:`run_plan`).
    """

    reachable: frozenset[str]
    dead_ends: frozenset[str]
    selectable: frozenset[tuple[str, int]]
    states_explored: int
    truncated: bool
    routes: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    count_totals: Mapping[tuple[str, int], frozenset[int]] = field(default_factory=dict)
    depth_sizes: tuple[int, ...] = ()
    origins: Mapping[str, int] = field(default_factory=dict)
    trail: Trail | None = None
    stopped: bool = False

    @property
    def terminal_reached(self) -> bool:
        """Whether the walk ever reached a state with no move available."""
        return bool(self.dead_ends)


@dataclass(frozen=True)
class Trail:
    """Shortest routes to everything a traced walk found.

    ``scenes`` maps each scene reached to the first state found there, and
    ``offers`` each ``(scene, choice index)`` offered to the first state that
    offered it; :meth:`route` turns such a state number into the authored
    choice indices that lead to it from the start (breadth-first, so the
    shortest). Kept as the walk's own parent arrays, so a route is built only
    when asked for.
    """

    scenes: Mapping[str, int]
    offers: Mapping[tuple[str, int], int]
    parent: array[int] = field(repr=False, compare=False)
    via: array[int] = field(repr=False, compare=False)

    def route(self, state: int) -> tuple[int, ...]:
        """The authored choice indices that first led to state ``state``."""
        return _route(self.parent, self.via, state)


@dataclass(frozen=True)
class WalkProgress:
    """A snapshot of a walk in flight, handed to an ``on_progress`` callback.

    ``states`` have been found so far; ``frontier`` of them are still waiting
    to be expanded; ``depth`` is how many choices from the start the walk is
    currently expanding.
    """

    states: int
    frontier: int
    depth: int


@dataclass(frozen=True)
class _VarAbstraction:
    """How to fold var values into the dedup key without losing behaviour.

    ``relevant`` is the set of vars any condition actually reads; a var no
    condition reads cannot change control flow, so it is dropped from the key
    entirely. ``ceiling`` maps a var that only ever increases to its highest
    threshold: past it, every value passes and fails exactly the same
    comparisons forever, so all of them are stored as ``math.inf`` and
    accumulating scores collapse to a finite range. (Not ``threshold + 1``:
    for a float threshold of 2**53 or more that sum *is* the threshold, and a
    value clamped to it would fail a ``gt`` it really passes.)
    ``floor`` is the mirror image: a var that never rises (no positive ``inc``;
    a ``set`` is fine, since it overwrites alike values alike) maps to its
    lowest threshold, and any value below it is stored as ``-math.inf`` --
    never ``threshold - 1`` (the same float trap) and never 0 (a threshold may
    be negative). All three folds are exact: two states sharing a key are
    bisimilar.

    A var in ``ceiling_inclusive`` folds its ceiling itself too: every value
    *at or above* it is stored as ``math.inf``. That is exact when the only
    operators any condition compares the var with at that threshold are
    ``gte`` and ``lt`` (see :func:`top_class_inclusive`), which answer the
    same for the threshold as for everything above it. ``floor_inclusive`` is
    the mirror image, for ``lte`` and ``gt`` at the floor.
    """

    relevant: frozenset[str]
    ceiling: dict[str, float]
    floor: dict[str, float] = field(default_factory=dict)
    ceiling_inclusive: frozenset[str] = frozenset()
    floor_inclusive: frozenset[str] = frozenset()


#: Operators that answer the same at a threshold as just above it.
_TOP_FOLDS = frozenset({"gte", "lt"})
#: Operators that answer the same at a threshold as just below it.
_BOTTOM_FOLDS = frozenset({"lte", "gt"})


def top_class_inclusive(ops: Iterable[str]) -> bool:
    """Whether a var's highest threshold joins the class of values above it.

    ``ops`` are every operator any condition compares the var with at that
    threshold. ``gte c`` and ``lt c`` answer the same for ``c`` as for any
    value above it (and every lower threshold does too), so when those are the
    only ones, ``c`` and everything above it behave alike; ``gt``, ``lte``,
    ``eq`` and ``ne`` tell ``c`` apart. The one rule the walk's ceiling and
    the region checks' arrival classes share, so they agree on what a class is.
    """
    return set(ops) <= _TOP_FOLDS


def bottom_class_inclusive(ops: Iterable[str]) -> bool:
    """The mirror of :func:`top_class_inclusive`, for a var's lowest threshold."""
    return set(ops) <= _BOTTOM_FOLDS


def _var_abstraction(story: Story) -> _VarAbstraction:
    relevant: set[str] = set()
    # Every threshold each var is compared with, and the operators used there.
    thresholds: dict[str, dict[float, set[str]]] = {}
    not_monotone: set[str] = set()
    rises: set[str] = set()
    for scene in story.scenes.values():
        for choice in scene.choices:
            for gate in choice.gates:
                for check in gate.var_checks:
                    relevant.add(check.name)
                    at = thresholds.setdefault(check.name, {})
                    at.setdefault(check.value, set()).add(check.op)
            if choice.effect is not None:
                for op in choice.effect.var_ops:
                    # `set`, or any decrease, breaks the "only ever rises" rule.
                    if op.op == "set" or op.value < 0:
                        not_monotone.add(op.name)
                    if op.op == "inc" and op.value > 0:
                        rises.add(op.name)
    ceiling = {
        name: max(values)
        for name, values in thresholds.items()
        if name not in not_monotone
    }
    floor = {
        name: min(values) for name, values in thresholds.items() if name not in rises
    }
    return _VarAbstraction(
        frozenset(relevant),
        ceiling,
        floor,
        ceiling_inclusive=frozenset(
            name
            for name, cap in ceiling.items()
            if top_class_inclusive(thresholds[name][cap])
        ),
        floor_inclusive=frozenset(
            name
            for name, low in floor.items()
            if bottom_class_inclusive(thresholds[name][low])
        ),
    )


class _VarSpace:
    """Interns folded var vectors, so a state carries one small id for them.

    A vector holds the relevant vars in sorted-name order. A rising var past
    its ceiling (or at it, when that is inclusive) is stored as ``math.inf``
    and a falling one below its floor as ``-math.inf`` -- exact, since such a
    value already answers every comparison it meets the way any further value
    would, and can only go further -- so values that behave alike share one id.
    """

    def __init__(self, abstraction: _VarAbstraction):
        self.names = sorted(abstraction.relevant)
        self.slot = {name: i for i, name in enumerate(self.names)}
        self._caps = tuple(
            (slot, abstraction.ceiling[name], name in abstraction.ceiling_inclusive)
            for slot, name in enumerate(self.names)
            if name in abstraction.ceiling
        )
        self._floors = tuple(
            (slot, abstraction.floor[name], name in abstraction.floor_inclusive)
            for slot, name in enumerate(self.names)
            if name in abstraction.floor
        )
        self.vectors: list[tuple[float, ...]] = []
        self._ids: dict[tuple[float, ...], int] = {}

    def intern(self, values: list[float]) -> int:
        for slot, cap, inclusive in self._caps:
            if values[slot] > cap or (inclusive and values[slot] == cap):
                values[slot] = math.inf
        for slot, low, inclusive in self._floors:
            if values[slot] < low or (inclusive and values[slot] == low):
                values[slot] = -math.inf
        vector = tuple(values)
        vid = self._ids.setdefault(vector, len(self.vectors))
        if vid == len(self.vectors):
            self.vectors.append(vector)
        return vid


class _VarGate:
    """A choice's ``vars`` comparisons, answered once per var-vector id."""

    def __init__(self, space: _VarSpace, checks: Iterable[tuple[int, str, float]]):
        self._space = space
        self._checks = tuple(checks)
        self._memo: dict[int, bool] = {}
        #: The var slots this gate reads, as a bitmask over slot numbers.
        self.reads = _slots(slot for slot, _op, _value in self._checks)

    def passes(self, vid: int) -> bool:
        verdict = self._memo.get(vid)
        if verdict is None:
            values = self._space.vectors[vid]
            verdict = all(compare(op, values[slot], v) for slot, op, v in self._checks)
            self._memo[vid] = verdict
        return verdict


def _slots(slots: Iterable[int]) -> int:
    """A set of var slot numbers as a bitmask."""
    mask = 0
    for slot in slots:
        mask |= 1 << slot
    return mask


class _VarEffect:
    """A choice's var ops on the relevant vars, as a memoised id -> id map.

    ``dead`` names slots to reset to 0 afterwards: vars no condition can read
    again from where the choice leads (see :meth:`Plan._fold_dead_state`).
    """

    def __init__(
        self,
        space: _VarSpace,
        ops: Iterable[tuple[int, str, float]],
        dead: Iterable[int] = (),
    ):
        self._space = space
        self.ops = tuple(ops)
        self._dead = tuple(dead)
        self._memo: dict[int, int] = {}
        #: Slots the ops write, and the subset a `set` overwrites outright.
        self.writes = _slots(slot for slot, _op, _value in self.ops)
        self.kills = _slots(slot for slot, op, _value in self.ops if op == "set")

    def apply(self, vid: int) -> int:
        out = self._memo.get(vid)
        if out is None:
            values = list(self._space.vectors[vid])
            for slot, op, value in self.ops:
                values[slot] = value if op == "set" else values[slot] + value
            for slot in self._dead:
                values[slot] = 0
            out = self._space.intern(values)
            self._memo[vid] = out
        return out


class _CountGate:
    """A ``count`` condition over state bits: its total and its verdict.

    ``masks`` has one bit per name as listed, so a name listed twice counts
    twice, exactly as :func:`~nanorpg.engine.state.counted` does; when no name
    repeats, the total is a single popcount.
    """

    def __init__(self, check: CountCheck, masks: tuple[int, ...]):
        self._masks = masks
        self._mask = 0
        for mask in masks:
            self._mask |= mask
        #: Every flag and item bit the count names.
        self.reads = self._mask
        self._distinct = len(set(masks)) == len(masks)
        # A total is at most one per listed name; precompute every verdict.
        self._verdicts = tuple(
            all(compare(op, total, value) for op, value in check.ops)
            for total in range(len(masks) + 1)
        )

    def total(self, state: int) -> int:
        if self._distinct:
            return (state & self._mask).bit_count()
        return sum(1 for mask in self._masks if state & mask)

    def passes(self, state: int) -> bool:
        return self._verdicts[self.total(state)]


class _Move(NamedTuple):
    """One authored choice, compiled to bit operations on a state int."""

    authored: int  # the choice's index in its scene
    number: int  # its position in Plan.pairs, across the whole story
    once: int  # the choice's consumed bit if it is one-time, else 0
    need: int  # every flag and item the condition requires
    any_of: int  # flags one of which must be set (0: no such requirement)
    none_of: int  # flags none of which may be set
    count_gate: _CountGate | None  # the ``if`` count, whose totals are recorded
    var_gate: _VarGate | None
    more: tuple[_CountGate, ...]  # any further ``any``/``count`` a ``when`` adds
    keep: int  # AND mask: clears the scene, cleared flags and removed items
    put: int  # OR mask: the goto scene, set flags, added items, the once bit
    var_effect: _VarEffect | None


def live_fixpoint(
    reads: Sequence[int], edges: Iterable[tuple[int, int, int]]
) -> list[int]:
    """What is *live* at each scene: read there, or later, before overwritten.

    ``reads[s]`` is a bitmask of the keys scene ``s`` reads; each edge
    ``(here, there, kills)`` is a static ``goto`` from scene ``here`` to scene
    ``there`` that overwrites the keys in ``kills`` on the way. The result is
    the least fixpoint of ``live[s] = reads[s] | (live[t] & ~kills)`` over
    every edge ``s -> t``: a key is live at ``s`` when some path from ``s``
    reads it before any edge on the path kills it. Gates are ignored (every
    edge counts), so this is a superset of what any play can read -- the one
    direction a fold needs. Shared by the walk's dead-state fold and the
    region checks' "what must a region declare it reads".
    """
    n = len(reads)
    into: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for here, there, kills in edges:
        into[there].append((here, kills))
    live = list(reads)
    pending = list(range(n))
    queued = [True] * n
    while pending:
        there = pending.pop()
        queued[there] = False
        for here, kills in into[there]:
            grown = live[here] | (live[there] & ~kills)
            if grown != live[here]:
                live[here] = grown
                if not queued[here]:
                    queued[here] = True
                    pending.append(here)
    return live


class Plan:
    """A story compiled for the walk: a bit layout plus every scene's moves.

    Bits from the bottom: the scene index, then one bit per flag, item and
    one-time choice, then (from ``top`` up) the interned var-vector id.
    """

    def __init__(self, story: Story) -> None:
        self.scene_ids = list(story.scenes)
        index_of = {sid: i for i, sid in enumerate(self.scene_ids)}
        self._shift = (len(self.scene_ids) - 1).bit_length()
        self._bits: dict[tuple[str, str], int] = {}
        self.vars = _VarSpace(_var_abstraction(story))

        # Every (scene id, choice index) in the story, numbered across scenes.
        self.pairs: list[tuple[str, int]] = []
        self.moves: list[tuple[_Move, ...]] = []
        self.counted: list[tuple[tuple[tuple[str, int], _CountGate], ...]] = []
        scene_mask = (1 << self._shift) - 1
        for scene in story.scenes.values():
            moves: list[_Move] = []
            counted: list[tuple[tuple[str, int], _CountGate]] = []
            for index, choice in enumerate(scene.choices):
                move = self._compile(scene.id, index, choice, scene_mask, index_of)
                moves.append(move)
                if move.count_gate is not None:
                    counted.append(((scene.id, index), move.count_gate))
            self.moves.append(tuple(moves))
            self.counted.append(tuple(counted))

        # The starting flags and items get bits before the layout is fixed.
        self._mask("flag", story.initial.flags)
        self._mask("item", story.initial.items)
        self.scene_mask = scene_mask
        self.top = self._shift + len(self._bits)
        self.index_of = index_of
        self.live_bits, self.live_vars = self._fold_dead_state()
        self.start = self.encode(
            story.start,
            flags=story.initial.flags,
            items=story.initial.items,
            vars=dict(story.initial.vars),
        )

    def encode(
        self,
        scene: str,
        *,
        flags: Iterable[str] = (),
        items: Iterable[str] = (),
        vars: Mapping[str, float] | None = None,
        consumed: Iterable[str] = (),
    ) -> int:
        """The state int for a player at ``scene`` holding this state.

        ``consumed`` are the keys (:func:`~nanorpg.engine.state.choice_key`)
        of one-time choices already taken -- state a story's ``initial`` cannot
        express, which a walk started mid-story needs. The state is folded as
        every state the walk reaches is: what nothing can read from ``scene``
        on is forgotten, and vars are saturated. Names no condition reads have
        no bit and are dropped (they cannot matter).
        """
        here = self.index_of[scene]
        bits = 0
        for kind, names in (("flag", flags), ("item", items), ("once", consumed)):
            for name in names:
                bits |= self._bits.get((kind, name), 0)
        values = vars or {}
        vector = [
            values.get(name, 0) if self.live_vars[here] >> slot & 1 else 0
            for slot, name in enumerate(self.vars.names)
        ]
        return (
            (self.vars.intern(vector) << self.top)
            | (bits & self.live_bits[here])
            | here
        )

    def _fold_dead_state(self) -> tuple[list[int], list[int]]:
        """Reset state no condition can read again, so it stops splitting states.

        A flag, item or consumed bit is *live* at a scene when some choice of a
        scene reachable from it in the static graph -- every ``goto``, gates
        ignored -- reads it: an ``all``/``any``/``none``/``items`` condition
        (in its ``if`` or its ``when``), a ``count`` naming it, or (for a
        consumed bit) the one-time choice it belongs to. A var is live the same
        way through its ``vars`` gates, except that a ``set`` overwrites it, so
        liveness does not flow back across a choice that sets it (an ``inc``
        reads the old value, so it does). Every move then clears the bits and
        zeroes the vars that are dead where it lands, and the start state is
        folded the same way.

        Exact for everything the walk observes, because all of it is read by a
        condition at the scene where it is observed: which choices are offered
        (so selectable choices, dead ends, reachable scenes) and count totals.
        Merged states have identical futures, and breadth-first order is
        unchanged, so even the routes are the same; only ``states_explored``
        shrinks. It is computed on the story as passed in, so a merged
        expansion's late reads keep base state alive. **Any per-state
        observation added to the walk later must be added to the reads of the
        scene where it is made**, or this fold would merge states it can tell
        apart. A scene's ``paragraphs`` are deliberately *not* reads: they are
        cosmetic, the walk never evaluates them, and the lint checks their
        names statically instead (a per-state "paragraph never shows" check
        would have to make them reads, and pay for it in states).

        Returns the live bits and live var slots (a slot bitmask) per scene.
        """
        n = len(self.scene_ids)
        scene_mask = self.scene_mask
        read_bits = [0] * n
        read_vars = [0] * n
        edges: list[tuple[int, int, int]] = []  # (from, to, var slots set)
        for here, moves in enumerate(self.moves):
            for move in moves:
                read_bits[here] |= move.once | move.need | move.any_of
                read_bits[here] |= move.none_of
                if move.count_gate is not None:
                    read_bits[here] |= move.count_gate.reads
                for gate in move.more:
                    read_bits[here] |= gate.reads
                if move.var_gate is not None:
                    read_vars[here] |= move.var_gate.reads
                kills = move.var_effect.kills if move.var_effect is not None else 0
                edges.append((here, move.put & scene_mask, kills))

        # A bit is never killed here (a write is not treated as a kill: exact,
        # just less sharp); a var is killed by a `set`.
        live_bits = live_fixpoint(read_bits, [(f, t, 0) for f, t, _k in edges])
        live_vars = live_fixpoint(read_vars, edges)

        foldable = ((1 << self.top) - 1) & ~scene_mask
        for here, moves in enumerate(self.moves):
            folded: list[_Move] = []
            for move in moves:
                there = move.put & scene_mask
                keep = live_bits[there] | ~foldable
                effect = move.var_effect
                ops = effect.ops if effect is not None else ()
                writes = effect.writes if effect is not None else 0
                # A var already dead here holds its reset value unless this move
                # writes it, so only those live here or written need resetting.
                dead = (live_vars[here] | writes) & ~live_vars[there]
                if dead:
                    reset = [i for i in range(len(self.vars.names)) if dead >> i & 1]
                    effect = _VarEffect(self.vars, ops, reset)
                folded.append(
                    move._replace(
                        keep=move.keep & keep, put=move.put & keep, var_effect=effect
                    )
                )
            self.moves[here] = tuple(folded)
        return live_bits, live_vars

    def _bit(self, kind: str, name: str) -> int:
        bit = self._bits.get((kind, name))
        if bit is None:
            bit = 1 << (self._shift + len(self._bits))
            self._bits[(kind, name)] = bit
        return bit

    def _mask(self, kind: str, names: Iterable[str]) -> int:
        mask = 0
        for name in names:
            mask |= self._bit(kind, name)
        return mask

    def _compile(
        self,
        scene_id: str,
        index: int,
        choice: Choice,
        scene_mask: int,
        index_of: Mapping[str, int],
    ) -> _Move:
        if not (choice.once or choice.condition or choice.when or choice.effect):
            # A bare move (most of a slice): no bits, no gates, no effect.
            self.pairs.append((scene_id, index))
            put = index_of[choice.goto]
            number = len(self.pairs) - 1
            return _Move(
                index, number, 0, 0, 0, 0, None, None, (), ~scene_mask, put, None
            )
        once = self._bit("once", choice_key(scene_id, index)) if choice.once else 0
        need = any_of = none_of = 0
        count: _CountGate | None = None
        more: list[_CountGate] = []
        var_checks: list[tuple[int, str, float]] = []
        # `if` first, so its `any` and `count` take the fast slots (and its
        # count's totals are the ones recorded); a `when` is ANDed on top. Two
        # conditions' masks and var checks simply combine; a second `any` or
        # `count` cannot share a slot, so it becomes an extra gate (an `any`
        # is a count of at least one).
        conds = [c for c in (choice.condition, choice.when) if c is not None]
        for cond in conds:
            need |= self._mask("flag", cond.all_flags) | self._mask("item", cond.items)
            none_of |= self._mask("flag", cond.none_flags)
            if cond.any_flags:
                if any_of:
                    check = CountCheck(cond.any_flags, (), (("gte", 1),))
                    more.append(self._count_gate(check))
                else:
                    any_of = self._mask("flag", cond.any_flags)
            if cond.count is not None:
                if cond is choice.condition:
                    count = self._count_gate(cond.count)
                else:
                    more.append(self._count_gate(cond.count))
            var_checks.extend(
                (self.vars.slot[c.name], c.op, c.value) for c in cond.var_checks
            )
        var_gate = _VarGate(self.vars, var_checks) if var_checks else None

        # Flags: the last write to a name wins. Items: adds, then removes.
        put = once | index_of[choice.goto]
        clear = scene_mask
        var_effect: _VarEffect | None = None
        effect = choice.effect
        if effect is not None:
            for name, value in effect.set_flags:
                bit = self._bit("flag", name)
                if value:
                    put, clear = put | bit, clear & ~bit
                else:
                    put, clear = put & ~bit, clear | bit
            added = self._mask("item", effect.add_items)
            removed = self._mask("item", effect.remove_items)
            put |= added & ~removed
            clear |= removed
            ops = [
                (self.vars.slot[op.name], op.op, op.value)
                for op in effect.var_ops
                if op.name in self.vars.slot
            ]
            if ops:
                var_effect = _VarEffect(self.vars, ops)
        self.pairs.append((scene_id, index))
        return _Move(
            index,
            len(self.pairs) - 1,
            once,
            need,
            any_of,
            none_of,
            count,
            var_gate,
            tuple(more),
            ~clear,
            put,
            var_effect,
        )

    def _count_gate(self, check: CountCheck) -> _CountGate:
        masks = tuple(self._bit("flag", f) for f in check.flags) + tuple(
            self._bit("item", i) for i in check.items
        )
        return _CountGate(check, masks)


def compile_plan(story: Story) -> Plan:
    """``story`` compiled for walking: compile once, then :func:`run_plan` it
    from as many start states as needed (each built with :meth:`Plan.encode`).

    Assumes the graph already validates (every ``goto`` resolves).
    """
    return Plan(story)


def walk_states(
    story: Story,
    *,
    max_states: int = DEFAULT_MAX_STATES,
    on_progress: Callable[[WalkProgress], None] | None = None,
    progress_every: int = PROGRESS_EVERY,
) -> WalkResult:
    """Walk the reachable state space of ``story`` into a :class:`WalkResult`.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first. ``max_states`` bounds the
    walk so an unbounded counter cannot hang it, and must be at least 1 -- a
    walk allowed no states would report a meaningless truncation.

    ``on_progress``, if given, is called with a :class:`WalkProgress` after
    every ``progress_every`` states expanded. The walk does no I/O of its own:
    whether and how often to show anything is the caller's choice.
    """
    plan = compile_plan(story)
    return run_plan(
        plan,
        (plan.start,),
        max_states=max_states,
        on_progress=on_progress,
        progress_every=progress_every,
    )


def run_plan(
    plan: Plan,
    starts: Sequence[int],
    *,
    max_states: int = DEFAULT_MAX_STATES,
    on_progress: Callable[[WalkProgress], None] | None = None,
    progress_every: int = PROGRESS_EVERY,
    trace: bool = False,
    until: str | tuple[str, int] | None = None,
) -> WalkResult:
    """Walk ``plan`` breadth-first from every state in ``starts`` at once.

    The engine of :func:`walk_states`, which starts from the story's own
    start. ``starts`` (built with :meth:`Plan.encode`) are depth 0 together,
    so states reachable from several of them are explored once; a start equal
    to an earlier one is dropped. With more than one start, ``origins`` in
    the result says which start (its position in ``starts``) each route
    begins at. With ``trace``, the result carries a :class:`Trail`: the
    shortest route to every scene reached and every choice offered.
    ``until`` (a scene id, or a ``(scene id, choice index)`` pair) stops the
    walk as soon as it is reached (offered): the result then says
    ``stopped``, and like a truncated one proves nothing by absence.
    Arguments as for :func:`walk_states`.
    """
    if max_states < 1:
        raise ValueError(f"max_states must be at least 1, got {max_states}")
    if progress_every < 1:
        raise ValueError(f"progress_every must be at least 1, got {progress_every}")
    top, scene_mask, low = plan.top, plan.scene_mask, (1 << plan.top) - 1
    # States are numbered in discovery order, so `states` doubles as the
    # breadth-first queue (`at` is its head), and how each was first reached is
    # two flat arrays -- the number of its parent and the choice taken there.
    # The starts come first, each its own root (no parent).
    states: list[int] = []
    root_of: list[int] = []  # for each root state, its position in `starts`
    seen: set[int] = set()
    for position, start in enumerate(starts):
        if start not in seen:
            seen.add(start)
            states.append(start)
            root_of.append(position)
    roots = len(states)
    # 4-byte entries while every state number fits in one, else 8.
    parent = array("i" if max_states < 2**31 else "q", [-1] * roots)
    via = array("i", [-1] * roots)
    routes: dict[str, tuple[int, ...]] = {}
    origins: dict[str, int] = {}
    count_totals: dict[tuple[str, int], set[int]] = {}

    reachable = bytearray(len(plan.scene_ids))
    dead_ends = bytearray(len(plan.scene_ids))
    picked = bytearray(len(plan.pairs))
    # The first state at each scene and offering each choice, for a trace.
    reached_at = [-1] * len(plan.scene_ids)
    offered_at = [-1] * len(plan.pairs)
    truncated = stopped = False
    goal_scene = goal_pair = -1
    if isinstance(until, str):
        goal_scene = plan.scene_ids.index(until)
    elif until is not None:
        goal_pair = plan.pairs.index(until)
    # Bound once: these run per successor, the walk's innermost loop.
    seen_add, enqueue = seen.add, states.append
    parent_append, via_append = parent.append, via.append

    # Breadth-first, each depth is one contiguous run of `states`: `begins`
    # holds where each begins, and the depth being expanded ends at `level_end`.
    begins = [0]
    level_end = roots
    report_at = progress_every if on_progress is not None else -1

    at = 0
    while at < len(states):
        if at == level_end:
            begins.append(at)
            level_end = len(states)
        if len(states) >= max_states:
            truncated = True
            break
        if at == report_at:
            report_at += progress_every
            # `on_progress` is set whenever report_at can be reached.
            assert on_progress is not None
            on_progress(WalkProgress(len(states), len(states) - at, len(begins) - 1))
        state = states[at]
        scene = state & scene_mask
        if not reachable[scene]:
            reachable[scene] = 1
            reached_at[scene] = at
        for pair, gate in plan.counted[scene]:
            count_totals.setdefault(pair, set()).add(gate.total(state))

        offered = False
        for (
            authored,
            number,
            once,
            need,
            any_of,
            none_of,
            count_gate,
            var_gate,
            more,
            keep,
            put,
            var_effect,
        ) in plan.moves[scene]:
            if state & once or (state & need) != need or state & none_of:
                continue
            if any_of and not state & any_of:
                continue
            if count_gate is not None and not count_gate.passes(state):
                continue
            if var_gate is not None and not var_gate.passes(state >> top):
                continue
            if more and not all(gate.passes(state) for gate in more):
                continue
            offered = True
            if not picked[number]:
                picked[number] = 1
                offered_at[number] = at
            nxt = (state & keep) | put
            if var_effect is not None:
                nxt = (nxt & low) | (var_effect.apply(state >> top) << top)
            if nxt not in seen:
                seen_add(nxt)
                enqueue(nxt)
                parent_append(at)
                via_append(authored)

        if not offered:
            dead_ends[scene] = 1
            name = plan.scene_ids[scene]
            if name not in routes:
                routes[name] = _route(parent, via, at)
                if len(starts) > 1:
                    origins[name] = root_of[_root(parent, at)]
        at += 1
        if (goal_scene >= 0 and reachable[goal_scene]) or (
            goal_pair >= 0 and picked[goal_pair]
        ):
            stopped = True
            break

    return WalkResult(
        reachable=_named(plan.scene_ids, reachable),
        dead_ends=_named(plan.scene_ids, dead_ends),
        selectable=_named(plan.pairs, picked),
        states_explored=len(states),
        truncated=truncated,
        stopped=stopped,
        routes=routes,
        count_totals={key: frozenset(seen) for key, seen in count_totals.items()},
        depth_sizes=tuple(
            end - begin
            for begin, end in zip(begins, [*begins[1:], level_end], strict=True)
        ),
        origins=origins,
        trail=Trail(
            {n: i for n, i in zip(plan.scene_ids, reached_at, strict=True) if i >= 0},
            {p: i for p, i in zip(plan.pairs, offered_at, strict=True) if i >= 0},
            parent,
            via,
        )
        if trace
        else None,
    )


def _named(names: Sequence[_T], marks: bytearray) -> frozenset[_T]:
    """The names whose position is marked."""
    return frozenset(name for name, mark in zip(names, marks, strict=True) if mark)


def _root(parent: array[int], number: int) -> int:
    """The start state (by number) that state ``number`` was first reached from."""
    while parent[number] >= 0:
        number = parent[number]
    return number


def _route(parent: array[int], via: array[int], number: int) -> tuple[int, ...]:
    """The choice indices that first led from the start to state ``number``."""
    steps: list[int] = []
    while parent[number] >= 0:
        steps.append(via[number])
        number = parent[number]
    return tuple(reversed(steps))
