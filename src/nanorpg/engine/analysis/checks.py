"""Structural checks: pluggable interpretations of a :class:`WalkResult`.

Each :class:`Check` reads the shared traversal (plus the story) and emits
:class:`Finding`\\ s; it never walks the graph itself. ``DEFAULT_CHECKS`` is the
built-in set, and :func:`~nanorpg.engine.analysis.report.analyze_story` accepts
any sequence, so a custom check is composed in without touching the walk or the
report:

    analyze_story(story, checks=[*DEFAULT_CHECKS, my_check])

Each check owns its own truncation policy. "Presence" findings (a soft-lock was
actually reached) are reported even from an incomplete walk; "absence" findings
(a choice was *never* selectable, a scene was *never* reached) are trustworthy
only from a complete walk, so those checks fall silent when ``truncated``.

The checks come in two families, and the type says which. A :class:`Check`
interprets the walk, and so inherits its truncation policy. A
:class:`StaticCheck` is a pure static read of the :class:`Story` -- state
written and never read back, a gate that can never open, art nothing names --
so it is handed no walk at all and stays trustworthy however the traversal
ended. ``STATIC_CHECKS`` is that second family alone, which is what lets
:func:`~nanorpg.engine.analysis.report.lint_story` run it without paying for a
traversal; ``DEFAULT_CHECKS`` is both families, every static check adapted by
:meth:`StaticCheck.as_check`, so ``--check`` reports exactly what it always did.

The lint resolves the story's declared addons to subtract state an addon puts on
screen: a var in a status bar *is* read, by the HUD rather than by a condition
(see :meth:`~nanorpg.engine.extensions.addons.Addon.declared_state`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

from nanorpg.engine.analysis.walk import WalkResult
from nanorpg.engine.extensions import DeclaredState, build_addons
from nanorpg.engine.models import Condition, Story
from nanorpg.engine.state import GameState, evaluate
from nanorpg.engine.validator import reachable_scenes

__all__ = [
    "DEFAULT_CHECKS",
    "STATIC_CHECKS",
    "Check",
    "Finding",
    "Severity",
    "StaticCheck",
]


class Severity(Enum):
    """Whether a finding makes a story unfinishable or is just worth a look."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    """One structural problem, named for the author who must act on it."""

    severity: Severity
    message: str


@dataclass(frozen=True)
class Check:
    """A named interpretation of a walk into findings."""

    name: str
    run: Callable[[Story, WalkResult], Sequence[Finding]]


@dataclass(frozen=True)
class StaticCheck:
    """A named reading of the story alone, needing no walk to answer.

    The narrower sibling of :class:`Check`: taking no :class:`WalkResult` is how
    a check declares that it costs nothing to run, which is what
    :func:`~nanorpg.engine.analysis.report.lint_story` relies on.
    """

    name: str
    run: Callable[[Story], Sequence[Finding]]

    def as_check(self) -> Check:
        """This check as a :class:`Check`, for a report that has walked anyway."""
        return Check(self.name, lambda story, _walk: self.run(story))


def _no_ending(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if not walk.truncated and not walk.terminal_reached:
        return [
            Finding(
                Severity.ERROR,
                "no path through the story reaches an ending "
                "(every route loops forever)",
            )
        ]
    return []


def _softlocks(story: Story, walk: WalkResult) -> Sequence[Finding]:
    findings: list[Finding] = []
    for scene_id in sorted(walk.dead_ends):
        # A dead end with authored choices means all of them were gated out.
        if story.scenes[scene_id].choices:
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"scene '{scene_id}' can be reached in a state where no choice "
                    f"is available -- the player is stranded with no way forward",
                )
            )
    return findings


def _dead_choices(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if walk.truncated:
        return []
    findings: list[Finding] = []
    for scene_id in sorted(walk.reachable):
        for index, choice in enumerate(story.scenes[scene_id].choices):
            if (scene_id, index) not in walk.selectable:
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene '{scene_id}' choice {index} ({choice.label!r}) can "
                        f"never be selected -- its condition is never satisfied on "
                        f"arrival",
                    )
                )
    return findings


def _ghost_scenes(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if walk.truncated:
        return []
    findings: list[Finding] = []
    for scene_id in sorted(reachable_scenes(story) - walk.reachable):
        findings.append(
            Finding(
                Severity.WARNING,
                f"scene '{scene_id}' is linked in the graph but never reached in "
                f"play -- the only links into it are gated out",
            )
        )
    return findings


def _truncation(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if not walk.truncated:
        return []
    return [
        Finding(
            Severity.WARNING,
            f"analysis stopped after exploring {walk.states_explored} states; "
            f"results may be incomplete (a var counting up inside a loop?)",
        )
    ]


# --------------------------------------------------------------------------- #
# Author lint: static reads of the story, independent of the walk
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Usage:
    """Every state name a story writes, and every one it reads back.

    Collected in one pass so each lint check is a set difference rather than
    its own traversal. ``items_written`` covers both ``add`` and ``remove``:
    an item a story only ever takes away is as unobservable as one it only
    ever grants.
    """

    flags_set: frozenset[str]
    flags_read: frozenset[str]
    vars_written: frozenset[str]
    vars_read: frozenset[str]
    items_written: frozenset[str]
    items_read: frozenset[str]
    art_used: frozenset[str]


def _usage(story: Story) -> _Usage:
    flags_set: set[str] = set()
    flags_read: set[str] = set()
    vars_written: set[str] = set()
    vars_read: set[str] = set()
    items_written: set[str] = set()
    items_read: set[str] = set()
    art_used: set[str] = set()

    for scene in story.scenes.values():
        if scene.art is not None:
            art_used.add(scene.art)
        for choice in scene.choices:
            if choice.effect is not None:
                flags_set.update(name for name, _value in choice.effect.set_flags)
                items_written.update(choice.effect.add_items)
                items_written.update(choice.effect.remove_items)
                vars_written.update(op.name for op in choice.effect.var_ops)
            if choice.condition is not None:
                flags_read.update(choice.condition.all_flags)
                flags_read.update(choice.condition.any_flags)
                flags_read.update(choice.condition.none_flags)
                items_read.update(choice.condition.items)
                vars_read.update(check.name for check in choice.condition.var_checks)

    return _Usage(
        flags_set=frozenset(flags_set),
        flags_read=frozenset(flags_read),
        vars_written=frozenset(vars_written),
        vars_read=frozenset(vars_read),
        items_written=frozenset(items_written),
        items_read=frozenset(items_read),
        art_used=frozenset(art_used),
    )


def _surfaced(story: Story) -> DeclaredState:
    """Fold the story's declared addons into the state they put on screen.

    Assumes the declarations resolve (the CLI has already built them); an
    unknown addon name raises the same ``ContentError`` it would at launch.
    """
    shown_vars: set[str] = set()
    inventory = False
    for addon in build_addons(story.addons):
        declared = addon.declared_state()
        shown_vars.update(declared.vars)
        inventory = inventory or declared.inventory
    return DeclaredState(tuple(sorted(shown_vars)), inventory)


def _write_only_flags(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    return [
        Finding(
            Severity.WARNING,
            f"flag {name!r} is set by an effect but no condition ever reads it "
            f"-- setting it changes nothing",
        )
        for name in sorted(usage.flags_set - usage.flags_read)
    ]


def _unset_flags(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    return [
        Finding(
            Severity.WARNING,
            f"flag {name!r} is named by a condition but no effect ever sets it "
            f"-- a typo, or a renamed flag?",
        )
        for name in sorted(usage.flags_read - usage.flags_set)
    ]


def _write_only_vars(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    shown = frozenset(_surfaced(story).vars)
    return [
        Finding(
            Severity.WARNING,
            f"var {name!r} is written by an effect but no condition reads it and "
            f"no addon displays it -- its value is never observed",
        )
        for name in sorted(usage.vars_written - usage.vars_read - shown)
    ]


def _write_only_items(story: Story) -> Sequence[Finding]:
    # A story whose HUD lists the whole inventory observes every item in it, so
    # there is nothing here to find.
    if _surfaced(story).inventory:
        return []
    usage = _usage(story)
    return [
        Finding(
            Severity.WARNING,
            f"item {name!r} is added or removed by an effect but no condition "
            f"requires it and no addon displays the inventory -- holding it "
            f"changes nothing",
        )
        for name in sorted(usage.items_written - usage.items_read)
    ]


def _unsatisfiable_var_gates(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    findings: list[Finding] = []
    for scene_id in sorted(story.scenes):
        for index, choice in enumerate(story.scenes[scene_id].choices):
            if choice.condition is None:
                continue
            for check in choice.condition.var_checks:
                if check.name in usage.vars_written:
                    continue
                # Nothing writes the var, so it is 0 for the whole game: the
                # gate opens only if it already passes against a fresh state.
                # Asking the real evaluator keeps this from drifting out of
                # step with the comparison the play loop actually performs.
                if evaluate(Condition(var_checks=(check,)), GameState()):
                    continue
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene {scene_id!r} choice {index} gates on var "
                        f"{check.name!r} {check.op} {check.value:g}, which no "
                        f"effect ever writes -- the gate can never open",
                    )
                )
    return findings


def _unreferenced_art(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    return [
        Finding(
            Severity.WARNING,
            f"art {name!r} is loaded but no scene names it -- a renamed scene?",
        )
        for name in sorted(frozenset(story.art) - usage.art_used)
    ]


#: The author lint: every built-in check that reads the story alone. Cheap
#: enough to run on every save, which is what ``--validate`` does with it.
STATIC_CHECKS: tuple[StaticCheck, ...] = (
    StaticCheck("write-only-flag", _write_only_flags),
    StaticCheck("read-never-set-flag", _unset_flags),
    StaticCheck("write-only-var", _write_only_vars),
    StaticCheck("write-only-item", _write_only_items),
    StaticCheck("unsatisfiable-var-gate", _unsatisfiable_var_gates),
    StaticCheck("unreferenced-art", _unreferenced_art),
)

#: The built-in checks, in the order their findings appear in a report: the
#: structural readings of the walk first, then the static author lint. A report
#: that has already paid for the walk gets both families; ``STATIC_CHECKS`` is
#: the same lint checks, unadapted, for a caller that has not.
DEFAULT_CHECKS: tuple[Check, ...] = (
    Check("no-ending", _no_ending),
    Check("softlock", _softlocks),
    Check("dead-choice", _dead_choices),
    Check("ghost-scene", _ghost_scenes),
    Check("truncation", _truncation),
    *(check.as_check() for check in STATIC_CHECKS),
)
