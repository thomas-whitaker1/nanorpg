"""A frozen copy of the analysis walk as it stood before it was optimised.

This is the oracle for ``tests/test_walk_equivalence.py``: the obviously-correct
traversal (clone a ``GameState``, build a key of frozensets, evaluate every
condition through :mod:`nanorpg.engine.state`), kept verbatim so an optimised
walk can be proved to return an identical :class:`WalkResult` -- the same
states counted, in the same breadth-first order, so even the shortest routes
and the truncation point agree. Do not optimise this file; that is the point.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from nanorpg.engine.analysis.walk import DEFAULT_MAX_STATES, WalkResult
from nanorpg.engine.models import Story
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
    counted,
    start_state,
)

__all__ = ["reference_walk_states"]

# A canonical, hashable snapshot of everything a condition can read, plus the
# current scene and the consumed-once set (which changes what is offered next).
_StateKey = tuple[
    str,  # scene id
    frozenset[str],  # flags
    frozenset[str],  # inventory (membership only; order is irrelevant to gates)
    tuple[tuple[str, float], ...],  # vars, sorted
    frozenset[str],  # consumed one-time choices
]


def _clone(state: GameState) -> GameState:
    return GameState(
        scene=state.scene,
        flags=set(state.flags),
        inventory=list(state.inventory),
        vars=dict(state.vars),
        consumed=set(state.consumed),
    )


@dataclass(frozen=True)
class _VarAbstraction:
    """How to fold var values into the dedup key without losing behaviour.

    ``relevant`` is the set of vars any condition actually reads; a var no
    condition reads cannot change control flow, so it is dropped from the key
    entirely. ``ceiling`` maps a var that only ever increases to the value past
    which it is forever indistinguishable (one above its highest threshold), so
    accumulating scores collapse to a finite range. Both folds are exact: two
    states sharing a key are bisimilar.
    """

    relevant: frozenset[str]
    ceiling: dict[str, float]

    def fold(self, state: GameState) -> tuple[tuple[str, float], ...]:
        folded: list[tuple[str, float]] = []
        for name in self.relevant:
            value = state.vars.get(name, 0)
            cap = self.ceiling.get(name)
            if cap is not None and value > cap:
                value = cap
            folded.append((name, value))
        folded.sort()
        return tuple(folded)


def _var_abstraction(story: Story) -> _VarAbstraction:
    relevant: set[str] = set()
    thresholds: dict[str, set[float]] = {}
    not_monotone: set[str] = set()
    for scene in story.scenes.values():
        for choice in scene.choices:
            for gate in choice.gates:
                for check in gate.var_checks:
                    relevant.add(check.name)
                    thresholds.setdefault(check.name, set()).add(check.value)
            if choice.effect is not None:
                for op in choice.effect.var_ops:
                    # `set`, or any decrease, breaks the "only ever rises" rule.
                    if op.op == "set" or op.value < 0:
                        not_monotone.add(op.name)
    ceiling = {
        name: max(values) + 1
        for name, values in thresholds.items()
        if name not in not_monotone
    }
    return _VarAbstraction(frozenset(relevant), ceiling)


def _key(state: GameState, abstraction: _VarAbstraction) -> _StateKey:
    return (
        state.scene,
        frozenset(state.flags),
        frozenset(state.inventory),
        abstraction.fold(state),
        frozenset(state.consumed),
    )


def reference_walk_states(
    story: Story, *, max_states: int = DEFAULT_MAX_STATES
) -> WalkResult:
    """Walk the reachable state space of ``story`` into a :class:`WalkResult`.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first. ``max_states`` bounds the
    walk so an unbounded counter cannot hang it, and must be at least 1 -- a
    walk allowed no states would report a meaningless truncation.
    """
    if max_states < 1:
        raise ValueError(f"max_states must be at least 1, got {max_states}")
    abstraction = _var_abstraction(story)
    start = start_state(story)
    start_key = _key(start, abstraction)
    queue: deque[tuple[GameState, _StateKey]] = deque([(start, start_key)])
    # Every state seen, mapped to how it was first reached: (parent, choice).
    parents: dict[_StateKey, tuple[_StateKey, int] | None] = {start_key: None}
    routes: dict[str, tuple[int, ...]] = {}
    count_totals: dict[tuple[str, int], set[int]] = {}

    reachable: set[str] = set()
    dead_ends: set[str] = set()
    selectable: set[tuple[str, int]] = set()
    truncated = False

    while queue:
        if len(parents) >= max_states:
            truncated = True
            break
        state, state_key = queue.popleft()
        scene = story.scenes[state.scene]
        reachable.add(state.scene)
        for index, choice in enumerate(scene.choices):
            if choice.condition is not None and choice.condition.count is not None:
                count_totals.setdefault((state.scene, index), set()).add(
                    counted(choice.condition.count, state)
                )

        offered = available_choices(scene, state)
        if not offered:
            dead_ends.add(state.scene)
            routes.setdefault(state.scene, _route(parents, state_key))
            continue

        for index, choice in offered:
            selectable.add((state.scene, index))
            nxt = _clone(state)
            commit_choice(scene, index, nxt)
            nxt.scene = choice.goto
            key = _key(nxt, abstraction)
            if key not in parents:
                parents[key] = (state_key, index)
                queue.append((nxt, key))

    return WalkResult(
        reachable=frozenset(reachable),
        dead_ends=frozenset(dead_ends),
        selectable=frozenset(selectable),
        states_explored=len(parents),
        truncated=truncated,
        routes=routes,
        count_totals={key: frozenset(seen) for key, seen in count_totals.items()},
    )


def _route(
    parents: Mapping[_StateKey, tuple[_StateKey, int] | None], key: _StateKey
) -> tuple[int, ...]:
    """The choice indices that first led from the start to ``key``."""
    steps: list[int] = []
    link = parents[key]
    while link is not None:
        key, index = link
        steps.append(index)
        link = parents[key]
    return tuple(reversed(steps))
