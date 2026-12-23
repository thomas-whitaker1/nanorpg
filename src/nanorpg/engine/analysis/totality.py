"""The total-choices lint: no scene can leave the player with nothing.

A scene with choices is **total** when, in every valuation of the keys its
conditions read that the invariants allow (var facts, groups -- see
:mod:`.domains`), at least one of its choices is offered. A total scene can
never strand the player, whatever state play arrives in, so in a story checked
``"regions"`` it needs no walk at all.

A ``once`` choice never counts toward totality: its consumed bit is state this
lint does not track, so the sound reading is "it may already be gone".

The lint runs only in ``regions`` mode -- a story walked whole already knows
exactly which states arrive where -- and only for scenes outside every region:
a region's walk decides its own scenes with the arrival states actually
possible.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from nanorpg.engine.analysis.domains import (
    LINT_CAP,
    Exclusive,
    Key,
    Valuation,
    VarFacts,
    condition_cells,
    condition_keys,
    count_valuations,
    describe_valuation,
    exclusives,
    holds,
    never_set,
    state_pairs,
    valuations,
    var_facts,
)
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.models import Choice, Scene, Story

__all__ = ["not_total", "relying_on_regions", "scene_gap"]


def scene_gap(
    scene: Scene,
    facts: Mapping[str, VarFacts],
    groups: Sequence[Exclusive],
    unset: frozenset[Key] = frozenset(),
) -> Valuation | int | None:
    """Where ``scene`` offers nothing: a valuation, or too wide to say.

    ``None`` when the scene is total (or an ending); the first valuation, in
    the enumerator's fixed order, in which no choice is available; or, when
    the scene reads more combinations than :data:`LINT_CAP`, how many.

    A scene too wide to decide whole may still be proved total by part of it:
    if the choices reading the fewest keys -- as many as fit under the cap --
    are total on their own, so is the scene (a hub of gated ventures with a
    total "pass the season / end the era" pair, say).
    """
    live = [choice for choice in scene.choices if not choice.once]
    if not scene.choices or any(not choice.gates for choice in live):
        return None
    size = _size(live, facts, groups, unset)
    if size <= LINT_CAP:
        return _first_gap(live, facts, groups, unset)
    ordered = sorted(live, key=lambda c: len(_keys([c])))
    # Checked as the part grows: the narrowest choices usually settle it early.
    for count in range(1, len(ordered)):
        part = ordered[:count]
        fits = _size(part, facts, groups, unset) <= LINT_CAP
        if fits and _first_gap(part, facts, groups, unset) is None:
            return None
    return size


def _keys(choices: Sequence[Choice]) -> set[Key]:
    return set().union(*(condition_keys(g) for c in choices for g in c.gates))


def _size(
    choices: Sequence[Choice],
    facts: Mapping[str, VarFacts],
    groups: Sequence[Exclusive],
    unset: frozenset[Key],
) -> int:
    gates = [g for c in choices for g in c.gates]
    return count_valuations(
        _keys(choices), condition_cells(gates, facts), groups, unset
    )


def _first_gap(
    choices: Sequence[Choice],
    facts: Mapping[str, VarFacts],
    groups: Sequence[Exclusive],
    unset: frozenset[Key],
) -> Valuation | None:
    """The first valuation in which none of ``choices`` is available."""
    gates = [g for c in choices for g in c.gates]
    var_cells = condition_cells(gates, facts)
    for valuation in valuations(_keys(choices), var_cells, groups, unset):
        if not any(all(holds(g, valuation) for g in c.gates) for c in choices):
            return valuation
    return None


def _once_note(scene: Scene) -> str:
    """Why a one-time choice was not counted, when the scene has any."""
    once = [str(i) for i, choice in enumerate(scene.choices) if choice.once]
    if not once:
        return ""
    if len(once) == 1:
        return (
            f" (one-time choice {once[0]} does not count: it may already have "
            "been taken)"
        )
    listed = ", ".join(once[:-1]) + " and " + once[-1]
    return (
        f" (one-time choices {listed} do not count: they may already have been taken)"
    )


def relying_on_regions(story: Story, inside: frozenset[str]) -> list[str]:
    """The scenes of ``inside`` (region members) that are not total on their own.

    Their soft-lock proof is their region's walk, which ``--validate`` does
    not run; it says how many are waiting on one.
    """
    facts = var_facts(story)
    groups = exclusives(story)
    unset = never_set(story)
    return [
        scene_id
        for scene_id in sorted(inside)
        if scene_gap(story.scenes[scene_id], facts, groups, unset) is not None
    ]


def not_total(story: Story, exempt: frozenset[str] = frozenset()) -> list[Finding]:
    """``not-total`` and ``not-total-undecided``: every scene that may strand.

    Only in ``regions`` mode; scenes in ``exempt`` (members of some region)
    are left to their region's walk.
    """
    if story.check != "regions":
        return []
    facts = var_facts(story)
    groups = exclusives(story)
    unset = never_set(story)
    findings: list[Finding] = []
    for scene_id in sorted(story.scenes):
        if scene_id in exempt:
            continue
        scene = story.scenes[scene_id]
        gap = scene_gap(scene, facts, groups, unset)
        if gap is None:
            continue
        if isinstance(gap, int):
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"scene {scene_id!r} reads {gap} combinations of state in its "
                    "conditions -- too many to check every one. Give it a choice "
                    "with no condition, or declare a region around it.",
                    code="not-total-undecided",
                    scene=scene_id,
                )
            )
            continue
        keys = {
            k
            for c in scene.choices
            if not c.once
            for g in c.gates
            for k in condition_keys(g)
        }
        when = describe_valuation(gap, keys)
        where = f"when {when}" if when else "in any state"
        findings.append(
            Finding(
                Severity.WARNING,
                f"scene {scene_id!r} offers no choice {where}{_once_note(scene)}. "
                "Make the choices cover that case, or declare a region that rules "
                "it out.",
                code="not-total",
                scene=scene_id,
                state=state_pairs(gap, keys),
            )
        )
    return findings
