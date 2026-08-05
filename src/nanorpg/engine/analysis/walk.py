"""The shared state-space traversal that every structural check reads from.

This is the expensive half of ``nanorpg --check``: it walks the reachable state
space once -- following conditions and effects exactly as the play loop would --
and records raw observations into a :class:`WalkResult`. The checks in
:mod:`nanorpg.engine.analysis.checks` interpret those observations into findings;
they never traverse the graph themselves.

The walk dedups on a canonical state key, so it terminates for any finite state
space. A var incremented inside a loop is *not* finite; for that case the walk
stops at ``max_states`` and marks the result truncated, so a check never
certifies a story the walk did not finish exploring. Two exact folds tame the
state space: drop vars no condition reads, and saturate monotonically-rising
vars one past their highest threshold (see :class:`_VarAbstraction`).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from nanorpg.engine.models import Story
from nanorpg.engine.state import GameState, available_choices, commit_choice

__all__ = ["DEFAULT_MAX_STATES", "WalkResult", "walk_states"]

#: Default ceiling on states explored before the walk gives up and marks the
#: result truncated. Sized to fully explore the bundled stories (the largest,
#: ``olympiad`` layered with its expansions, is a few hundred thousand states)
#: with headroom, while still bailing quickly on an unbounded counter. A story
#: large enough to need more can raise it via ``--max-states`` (or the
#: ``max_states`` argument); cost is roughly linear in time and memory.
DEFAULT_MAX_STATES: int = 500_000

# A canonical, hashable snapshot of everything a condition can read, plus the
# current scene and the consumed-once set (which changes what is offered next).
_StateKey = tuple[
    str,  # scene id
    frozenset[str],  # flags
    frozenset[str],  # inventory (membership only; order is irrelevant to gates)
    tuple[tuple[str, float], ...],  # vars, sorted
    frozenset[str],  # consumed one-time choices
]


@dataclass(frozen=True)
class WalkResult:
    """Raw observations from one traversal of the reachable state space.

    ``reachable`` is every scene visited in play; ``dead_ends`` is the subset
    reached in a state offering no choices (an ending if the scene has no
    authored choices, a soft-lock if it does); ``selectable`` is every
    ``(scene, choice index)`` pair that was offered somewhere. ``truncated`` is
    set when the walk hit ``max_states`` before exhausting the space, which makes
    "absence" findings (dead choices, ghosts) untrustworthy.
    """

    reachable: frozenset[str]
    dead_ends: frozenset[str]
    selectable: frozenset[tuple[str, int]]
    states_explored: int
    truncated: bool

    @property
    def terminal_reached(self) -> bool:
        """Whether the walk ever reached a state with no move available."""
        return bool(self.dead_ends)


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
            if choice.condition is not None:
                for check in choice.condition.var_checks:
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


def walk_states(story: Story, *, max_states: int = DEFAULT_MAX_STATES) -> WalkResult:
    """Walk the reachable state space of ``story`` into a :class:`WalkResult`.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first. ``max_states`` bounds the
    walk so an unbounded counter cannot hang it.
    """
    abstraction = _var_abstraction(story)
    start = GameState(scene=story.start)
    queue: deque[GameState] = deque([start])
    seen: set[_StateKey] = {_key(start, abstraction)}

    reachable: set[str] = set()
    dead_ends: set[str] = set()
    selectable: set[tuple[str, int]] = set()
    truncated = False

    while queue:
        if len(seen) >= max_states:
            truncated = True
            break
        state = queue.popleft()
        scene = story.scenes[state.scene]
        reachable.add(state.scene)

        offered = available_choices(scene, state)
        if not offered:
            dead_ends.add(state.scene)
            continue

        for index, choice in offered:
            selectable.add((state.scene, index))
            nxt = _clone(state)
            commit_choice(scene, index, nxt)
            nxt.scene = choice.goto
            key = _key(nxt, abstraction)
            if key not in seen:
                seen.add(key)
                queue.append(nxt)

    return WalkResult(
        reachable=frozenset(reachable),
        dead_ends=frozenset(dead_ends),
        selectable=frozenset(selectable),
        states_explored=len(seen),
        truncated=truncated,
    )
