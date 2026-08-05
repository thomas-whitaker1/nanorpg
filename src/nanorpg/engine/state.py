"""Mutable player state, plus condition evaluation and effect application.

This module is the substrate that choices read (via ``if`` conditions) and write
(via ``effect``s). It also enforces ``once``: a one-time choice is recorded as
"consumed" when taken and is then filtered out of the available choices.

``GameState`` also carries the current scene id, so it is exactly what a save
file needs to capture. The play loop resolves that id to a ``Scene`` and updates
it on each transition.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from dataclasses import dataclass, field

from nanorpg.engine.models import Choice, Condition, Effect, Scene

__all__ = [
    "GameState",
    "apply_effect",
    "available_choices",
    "choice_key",
    "commit_choice",
    "evaluate",
]

# Comparison operators, keyed by the names used in condition `vars` blocks.
_COMPARATORS: dict[str, Callable[[float, float], bool]] = {
    "eq": operator.eq,
    "ne": operator.ne,
    "lt": operator.lt,
    "lte": operator.le,
    "gt": operator.gt,
    "gte": operator.ge,
}


@dataclass
class GameState:
    """Everything that changes as the player advances.

    ``scene`` is the id of the scene the player is currently in (empty until the
    loop places them at the story's start). ``flags`` is the set of flags
    currently set to true. ``vars`` defaults a missing variable to ``0`` when
    read. ``consumed`` holds the keys of one-time choices that have already been
    taken (see :func:`choice_key`).
    """

    scene: str = ""
    flags: set[str] = field(default_factory=set)
    inventory: list[str] = field(default_factory=list)
    vars: dict[str, float] = field(default_factory=dict)
    consumed: set[str] = field(default_factory=set)


def choice_key(scene_id: str, index: int) -> str:
    """Stable identifier for a choice, used to record ``once`` consumption."""
    return f"{scene_id}#{index}"


def evaluate(condition: Condition | None, state: GameState) -> bool:
    """Return whether ``condition`` passes against ``state``.

    A missing condition is always true. Each populated field is a separate
    requirement and all of them must hold (logical AND). An empty field imposes
    no requirement.
    """
    if condition is None:
        return True

    if not all(flag in state.flags for flag in condition.all_flags):
        return False
    if condition.any_flags and not any(
        flag in state.flags for flag in condition.any_flags
    ):
        return False
    if any(flag in state.flags for flag in condition.none_flags):
        return False
    if not all(item in state.inventory for item in condition.items):
        return False
    for check in condition.var_checks:
        actual = state.vars.get(check.name, 0)
        if not _COMPARATORS[check.op](actual, check.value):
            return False
    return True


def apply_effect(effect: Effect | None, state: GameState) -> None:
    """Mutate ``state`` in place according to ``effect`` (no-op if ``None``)."""
    if effect is None:
        return

    for name, value in effect.set_flags:
        if value:
            state.flags.add(name)
        else:
            state.flags.discard(name)

    for item in effect.add_items:
        # Inventory holds distinct named items; counts belong in `vars`.
        if item not in state.inventory:
            state.inventory.append(item)
    for item in effect.remove_items:
        if item in state.inventory:
            state.inventory.remove(item)

    for op in effect.var_ops:
        if op.op == "set":
            state.vars[op.name] = op.value
        else:  # "inc"
            state.vars[op.name] = state.vars.get(op.name, 0) + op.value


def available_choices(scene: Scene, state: GameState) -> list[tuple[int, Choice]]:
    """Choices currently offered in ``scene``, with their authored indices.

    Filters out choices whose condition fails and one-time choices already
    consumed. The returned indices are positions in ``scene.choices`` (used as
    the stable key for ``once`` and for committing the selection).
    """
    offered: list[tuple[int, Choice]] = []
    for index, choice in enumerate(scene.choices):
        if choice.once and choice_key(scene.id, index) in state.consumed:
            continue
        if evaluate(choice.condition, state):
            offered.append((index, choice))
    return offered


def commit_choice(scene: Scene, index: int, state: GameState) -> None:
    """Apply a chosen option's effect and record it if it is one-time.

    The caller is responsible for the subsequent transition to ``goto``.
    """
    choice = scene.choices[index]
    apply_effect(choice.effect, state)
    if choice.once:
        state.consumed.add(choice_key(scene.id, index))
