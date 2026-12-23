"""Witness repair: re-route a recorded route through regions that changed.

Filling a skeleton's stub with a real venture changes how many steps a route
takes through it, so every recorded route through that stub stops replaying
(or replays astray, to another scene). :func:`repair_route` re-routes one:
back from the refusal to a region entry the route stood in, it tries every
way through that region (played in the real engine) in place of the old
steps there, and keeps a splice only if the rest of the route then replays
to the same end -- the scene its label names, or wherever it ended. A route
it cannot repair is ``None``, never a guess. Analysis only: the CLI
(``--witness-out``) and the MCP server (``repair_witnesses``) compose it.
"""

from __future__ import annotations

import itertools
from collections import deque
from collections.abc import Sequence
from typing import Final

from nanorpg.engine.analysis.reach import replay
from nanorpg.engine.analysis.regions import declared_regions, members
from nanorpg.engine.models import Story
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
    start_state,
)

__all__ = ["needs_repair", "repair_route"]

#: How many region entries back from a refusal a repair tries.
REPAIR_ENTRIES: Final = 6

#: How many ways through one region a repair tries, and how many steps of
#: search it spends finding them.
REPAIR_PATHS: Final = 32
REPAIR_NODES: Final = 2000

#: The most old steps one splice may replace (a stub is usually one step).
REPAIR_SPAN: Final = 4

#: How many splices one route may need (one per region it crosses that
#: changed).
REPAIR_SPLICES: Final = 6


def _copy(state: GameState) -> GameState:
    return GameState(
        state.scene,
        set(state.flags),
        list(state.inventory),
        dict(state.vars),
        set(state.consumed),
    )


def _states(story: Story, route: Sequence[int]) -> tuple[list[GameState], int | None]:
    """The state before each step of ``route``, and the step refused (if any)."""
    state = start_state(story)
    seen: list[GameState] = []
    for step, index in enumerate(route):
        seen.append(_copy(state))
        scene = story.scenes[state.scene]
        if index not in {i for i, _c in available_choices(scene, state)}:
            return seen, step
        commit_choice(scene, index, state)
        state.scene = scene.choices[index].goto
    seen.append(_copy(state))
    return seen, None


def _ways_through(
    story: Story, start: GameState, inside: frozenset[str]
) -> list[list[int]]:
    """Ways from ``start`` (at a region's entry) out of the region, or to an
    ending in it, shortest first: at most :data:`REPAIR_PATHS`, found within
    :data:`REPAIR_NODES` steps of search (a region may loop)."""
    found: list[list[int]] = []
    queue: deque[tuple[GameState, list[int]]] = deque([(start, [])])
    expanded = 0
    while queue and len(found) < REPAIR_PATHS and expanded < REPAIR_NODES:
        state, path = queue.popleft()
        expanded += 1
        scene = story.scenes[state.scene]
        for index, choice in available_choices(scene, state):
            after = _copy(state)
            commit_choice(scene, index, after)
            after.scene = choice.goto
            if choice.goto not in inside or not story.scenes[choice.goto].choices:
                found.append([*path, index])
            else:
                queue.append((after, [*path, index]))
    return found[:REPAIR_PATHS]


def repair_route(story: Story, route: Sequence[int], label: str) -> list[int] | None:
    """``route`` re-routed through the regions it crosses, or ``None``.

    The repaired route must replay to the scene ``label`` names, when it names
    one, else simply replay to the end.
    """
    entries = declared_regions(story)
    target = label if label in story.scenes else None
    current = list(route)
    for _splice in range(REPAIR_SPLICES):
        seen, refused = _states(story, current)
        if refused is None:
            if target is None or seen[-1].scene == target:
                return current
            # It replays, but no longer to where its label says: it went
            # astray in a region that changed; look back from its end.
            refused = len(current)
        best: tuple[int, list[int]] | None = None
        # The region entries the route stood in, nearest the refusal first.
        stood = (at for at in range(refused, -1, -1) if seen[at].scene in entries)
        for at in itertools.islice(stood, REPAIR_ENTRIES):
            inside = members(story, seen[at].scene)
            for way in _ways_through(story, seen[at], inside):
                for span in range(1, min(REPAIR_SPAN, len(current) - at) + 1):
                    candidate = current[:at] + way + current[at + span :]
                    played = replay(story, candidate)
                    if played.blocked is None:
                        if target is None or played.scene == target:
                            return candidate
                        continue
                    # How far into the old route the candidate got.
                    progress = played.blocked[0] - len(way) + span
                    if progress > refused and (best is None or progress > best[0]):
                        best = (progress, candidate)
        if best is None:
            return None
        current = best[1]
    return None


def needs_repair(story: Story, route: Sequence[int], label: str) -> bool:
    """Whether ``route`` is refused, or replays to another scene than the one
    its ``label`` names (a label naming no scene claims nothing)."""
    played = replay(story, route)
    return played.blocked is not None or (
        label in story.scenes and played.scene != label
    )
