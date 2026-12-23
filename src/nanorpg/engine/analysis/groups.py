"""Prove each declared exclusive group by induction: ``group-broken``.

A group (``meta.json``'s ``groups``) says at most one of its flags and items is
ever set -- or, with ``exactly_one``, exactly one always. The walk-free checks
lean on that to rule out states play cannot reach, so it must be *true*, not
trusted. It is proved the usual way:

- **Base:** the starting state (``initial``) satisfies every group.
- **Step:** every choice whose effect writes a member of some group, taken
  from any state the groups allow and its own conditions pass, leaves every
  group it writes satisfied. Each such choice is decided exactly over every
  valuation of the members of the groups it writes plus the keys its
  conditions read (:mod:`.domains`); keys it neither reads nor writes cannot
  change the outcome.

A broken group voids every proof that uses it, so the finding is an error. It
runs in both modes: in a whole-walk story it only keeps the declaration
honest.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from nanorpg.engine.analysis.domains import (
    FLAG,
    ITEM,
    LINT_CAP,
    Exclusive,
    Key,
    VarFacts,
    apply_bits,
    condition_cells,
    condition_keys,
    count_valuations,
    exclusives,
    holds,
    never_set,
    valuations,
    var_facts,
)
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.models import Choice, Effect, Group, Story

__all__ = ["group_broken", "member_name"]


def member_name(key: Key) -> str:
    """A group member as a message names it: ``'sp_imma'`` or ``item 'ring'``."""
    kind, name = key
    return f"{name!r}" if kind == FLAG else f"{kind} {name!r}"


def _members(group: Group) -> tuple[Key, ...]:
    return tuple((FLAG, f) for f in group.flags) + tuple((ITEM, i) for i in group.items)


def _written(effect: Effect) -> set[Key]:
    """Every flag and item ``effect`` writes, whichever way."""
    return {(FLAG, name) for name, _value in effect.set_flags} | {
        (ITEM, i) for i in (*effect.add_items, *effect.remove_items)
    }


def _base(story: Story) -> list[Finding]:
    """Findings for groups the starting state already breaks."""
    start = {(FLAG, f) for f in story.initial.flags} | {
        (ITEM, i) for i in story.initial.items
    }
    findings: list[Finding] = []
    for group in story.groups:
        held = [m for m in _members(group) if m in start]
        if len(held) > 1:
            names = " and ".join(member_name(m) for m in held[:2])
            findings.append(
                Finding(
                    Severity.ERROR,
                    f"meta.json 'initial' sets {names}, both in group "
                    f"{group.name!r}, which allows at most one",
                )
            )
        elif group.exactly_one and not held:
            findings.append(
                Finding(
                    Severity.ERROR,
                    f"meta.json 'initial' sets none of group {group.name!r}, which "
                    "is exactly_one: give one of its members a starting value",
                )
            )
    return findings


def _breach(group: Group, before: frozenset[Key], after: frozenset[Key]) -> str | None:
    """How taking a choice from ``before`` to ``after`` breaks ``group``, if it does."""
    members = _members(group)
    held = [m for m in members if m in after]
    if len(held) > 1:
        fresh = [m for m in held if m not in before]
        if len(fresh) > 1:
            names = " and ".join(member_name(m) for m in fresh[:2])
            return (
                f"sets both {names}, breaking group {group.name!r} (at most one "
                "may be set). Set only one of them"
            )
        (new,) = fresh
        other = next(m for m in held if m != new)
        fix = (
            f'Add "none": {json.dumps([other[1]])} to its "if"'
            if other[0] == FLAG
            else 'Make its "if" rule that out'
        )
        return (
            f"can set {member_name(new)} while {member_name(other)} is set, "
            f"breaking group {group.name!r}. {fix}, or clear the other members "
            "in its effect"
        )
    if group.exactly_one and not held:
        (gone,) = [m for m in members if m in before]
        return (
            f"can clear {member_name(gone)} and leave group {group.name!r} with no "
            "member set, but the group is exactly_one. Set another member in the "
            "same effect"
        )
    return None


def _step(
    story: Story,
    scene_id: str,
    index: int,
    choice: Choice,
    groups: Sequence[Exclusive],
    facts: Mapping[str, VarFacts],
    unset: frozenset[Key],
) -> list[Finding]:
    """Findings for one choice whose effect writes some group member.

    ``facts`` and ``unset`` are the story's var facts and never-set bits,
    computed once by the caller: both read the whole story.
    """
    assert choice.effect is not None
    written = _written(choice.effect)
    touched = [g for g in story.groups if written & set(_members(g))]
    keys = {m for g in touched for m in _members(g)}
    for gate in choice.gates:
        keys |= condition_keys(gate)
    var_cells = condition_cells(choice.gates, facts)
    where = f"scene {scene_id!r} choice {index}"
    if count_valuations(keys, var_cells, groups, unset) > LINT_CAP:
        names = ", ".join(repr(g.name) for g in touched)
        return [
            Finding(
                Severity.ERROR,
                f"{where} writes group(s) {names}, but its conditions read too "
                "many keys to prove it keeps them; read fewer, or split it",
                scene=scene_id,
                choice=index,
            )
        ]
    broken: dict[str, str] = {}
    for valuation in valuations(keys, var_cells, groups, unset):
        if not all(holds(gate, valuation) for gate in choice.gates):
            continue
        after = apply_bits(choice.effect, valuation.bits)
        for group in touched:
            if group.name not in broken:
                why = _breach(group, valuation.bits, after)
                if why is not None:
                    broken[group.name] = why
    return [
        Finding(
            Severity.ERROR, f"{where} {broken[g.name]}.", scene=scene_id, choice=index
        )
        for g in touched
        if g.name in broken
    ]


def group_broken(story: Story) -> Sequence[Finding]:
    """``group-broken``: every way a declared group can fail to hold."""
    if not story.groups:
        return []
    groups = exclusives(story)
    members = {m for g in story.groups for m in _members(g)}
    findings = _base(story)
    facts, unset = var_facts(story), never_set(story)
    for scene_id in sorted(story.scenes):
        for index, choice in enumerate(story.scenes[scene_id].choices):
            if choice.effect is not None and _written(choice.effect) & members:
                findings += _step(story, scene_id, index, choice, groups, facts, unset)
    return findings
