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
(see :meth:`~nanorpg.engine.extensions.addons.Addon.declared_state`). Items are
never written-only: the default ``inventory`` command lists every item held,
so the player observes them all.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from nanorpg.engine.analysis.echoes import repeated_prose
from nanorpg.engine.analysis.findings import Check, Finding, Severity, StaticCheck
from nanorpg.engine.analysis.groups import group_broken
from nanorpg.engine.analysis.regions import region_scenes, static_findings
from nanorpg.engine.analysis.totality import not_total
from nanorpg.engine.analysis.walk import WalkResult
from nanorpg.engine.extensions import DeclaredState, build_addons
from nanorpg.engine.models import Choice, Condition, CountCheck, Story, term_refs
from nanorpg.engine.state import GameState, compare, evaluate
from nanorpg.engine.validator import reachable_scenes

__all__ = [
    "DEFAULT_CHECKS",
    "STATIC_CHECKS",
    "Check",
    "Finding",
    "Severity",
    "StaticCheck",
]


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
                    scene=scene_id,
                )
            )
    return findings


def _dead_choices(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if walk.truncated:
        return []
    findings: list[Finding] = []
    for scene_id in sorted(walk.reachable):
        for index, choice in enumerate(story.scenes[scene_id].choices):
            # A count that never reaches its threshold here is the more
            # specific explanation, and its own check reports it.
            if (scene_id, index) not in walk.selectable and not _count_blocks(
                story, walk, scene_id, index, choice
            ):
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene '{scene_id}' choice {index} ({choice.label!r}) can "
                        f"never be selected -- its condition is never satisfied on "
                        f"arrival",
                        scene=scene_id,
                        choice=index,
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
                scene=scene_id,
            )
        )
    return findings


# --------------------------------------------------------------------------- #
# Counts: a threshold more of the named state than the story can ever provide
# --------------------------------------------------------------------------- #


def _settable(story: Story) -> tuple[frozenset[str], frozenset[str]]:
    """Flags something can turn on, and items something can grant.

    Effects that set a flag true or add an item, plus the declared starting
    state. (Clearing a flag or removing an item never raises a count.)
    """
    flags = set(story.initial.flags)
    items = set(story.initial.items)
    for scene in story.scenes.values():
        for choice in scene.choices:
            if choice.effect is not None:
                flags.update(n for n, value in choice.effect.set_flags if value)
                items.update(choice.effect.add_items)
    return frozenset(flags), frozenset(items)


def _ceiling(story: Story, check: CountCheck) -> int:
    """The most of ``check``'s names that could ever be set or held at once."""
    flags, items = _settable(story)
    return sum(f in flags for f in check.flags) + sum(i in items for i in check.items)


def _holds(check: CountCheck, total: int) -> bool:
    """Whether a count of ``total`` passes every comparison in ``check``."""
    return all(compare(op, total, value) for op, value in check.ops)


def _describe(check: CountCheck) -> str:
    """``[a, b, c] gte 2`` -- a count as messages quote it."""
    names = ", ".join((*check.flags, *check.items))
    wanted = " and ".join(f"{op} {value:g}" for op, value in check.ops)
    return f"[{names}] {wanted}"


def _counted_choices(
    story: Story, *, when: bool = False
) -> list[tuple[str, int, CountCheck]]:
    """Every choice gated by a count in its ``if``, in story-id order.

    With ``when``, a count in a choice's ``when`` too. The walk records totals
    for the ``if`` count only, so only the static lint asks for both.
    """
    return [
        (scene_id, index, gate.count)
        for scene_id in sorted(story.scenes)
        for index, choice in enumerate(story.scenes[scene_id].choices)
        for gate in (choice.gates if when else (choice.condition,))
        if gate is not None and gate.count is not None
    ]


def _impossible(story: Story, check: CountCheck) -> bool:
    """No total the story could ever produce passes the count."""
    return not any(_holds(check, t) for t in range(_ceiling(story, check) + 1))


def _unsatisfiable_counts(story: Story) -> Sequence[Finding]:
    return [
        Finding(
            Severity.WARNING,
            f"scene {scene_id!r} choice {index} counts {_describe(check)}, but "
            f"at most {_ceiling(story, check)} of them can ever be set or held "
            "-- the gate can never open",
            scene=scene_id,
            choice=index,
        )
        for scene_id, index, check in _counted_choices(story, when=True)
        if _impossible(story, check)
    ]


def _count_blocks(
    story: Story, walk: WalkResult, scene_id: str, index: int, choice: Choice
) -> bool:
    """Whether ``choice`` (``index`` of a scene play reached) is shut by its count.

    True when the count is impossible outright, or when no total reached on
    arrival there in the walk passes it. The walk records totals for every
    count-gated choice of every scene it visits, so a reached scene has them.
    """
    if choice.condition is None or choice.condition.count is None:
        return False
    check = choice.condition.count
    totals = walk.count_totals[(scene_id, index)]
    return _impossible(story, check) or not any(_holds(check, t) for t in totals)


def _counts_out_of_reach(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if walk.truncated:
        return []
    findings: list[Finding] = []
    for scene_id, index, check in _counted_choices(story):
        totals = walk.count_totals.get((scene_id, index))
        # Unvisited scenes are the ghost check's; impossible counts the lint's.
        if totals is None or _impossible(story, check):
            continue
        if (scene_id, index) in walk.selectable or any(
            _holds(check, t) for t in totals
        ):
            continue
        seen = ", ".join(str(t) for t in sorted(totals))
        findings.append(
            Finding(
                Severity.WARNING,
                f"scene {scene_id!r} choice {index} counts {_describe(check)}, but "
                f"whenever the player is here the count is only {seen} -- enough "
                "of them exist, but never together on the way here",
                scene=scene_id,
                choice=index,
            )
        )
    return findings


#: How many of the deepest complete depths a truncation finding quotes.
_GROWTH_SHOWN = 6
#: Depths per window when judging the trend. A hub-and-spoke story alternates
#: big and small depths, so a window compares *peaks*, not neighbours.
_GROWTH_WINDOW = 4


def _growth(depth_sizes: Sequence[int]) -> str:
    """How the walk's frontier was moving when it stopped, for the author.

    The last few complete depths' new-state counts, and what their trend says
    about raising the budget: the largest depth in the latest window against
    the largest in the window before it. Empty when there is too little to
    show a trend.
    """
    window = min(_GROWTH_WINDOW, len(depth_sizes) // 2)
    if window == 0:
        return ""
    tail = depth_sizes[-_GROWTH_SHOWN:]
    counts = ", ".join(str(n) for n in tail)
    shown = f"new states at each of the last {len(tail)} depths: {counts}"
    recent = max(depth_sizes[-window:])
    earlier = max(depth_sizes[-2 * window : -window])
    if recent < earlier:
        return (
            f"{shown} -- shrinking, so a larger state budget will likely let it finish"
        )
    return (
        f"{shown} -- still growing, so a larger budget may never finish: look "
        "for a var counting up inside a loop, or many independent flags"
    )


def _truncation(story: Story, walk: WalkResult) -> Sequence[Finding]:
    if not walk.truncated:
        return []
    growth = _growth(walk.depth_sizes)
    why = growth if growth else "a var counting up inside a loop?"
    return [
        Finding(
            Severity.WARNING,
            f"analysis stopped after exploring {walk.states_explored} states; "
            f"results may be incomplete ({why})",
        )
    ]


# --------------------------------------------------------------------------- #
# Author lint: static reads of the story, independent of the walk
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Usage:
    """Every state name a story writes, and every one it reads back.

    Collected in one pass so each lint check is a set difference rather than
    its own traversal. There is no item half: the default ``inventory``
    command shows every item held, so no item is ever unobserved. ``*_read``
    is what choice conditions read; ``prose_*`` is
    what cosmetic conditions (paragraphs, term cases) read -- state the player
    observes through the text, kept apart because a typo there is reported
    in place.
    """

    flags_set: frozenset[str]
    flags_read: frozenset[str]
    vars_written: frozenset[str]
    vars_read: frozenset[str]
    art_used: frozenset[str]
    prose_flags: frozenset[str] = frozenset()
    prose_vars: frozenset[str] = frozenset()


def _prose_conditions(story: Story) -> list[tuple[str, str | None, Condition]]:
    """Every cosmetic condition: (what it is, the scene it is in, the condition).

    Paragraph and term conditions decide only what the player reads, never
    what they can do. Paragraphs in story-id order, then terms as declared.
    """
    paragraphs: list[tuple[str, str | None, Condition]] = [
        (f"scene {scene_id!r} paragraph {index}", scene_id, paragraph.condition)
        for scene_id in sorted(story.scenes)
        for index, paragraph in enumerate(story.scenes[scene_id].paragraphs)
    ]
    cases: list[tuple[str, str | None, Condition]] = [
        (f"term {term.name!r} case {index}", None, case.condition)
        for term in story.terms
        for index, case in enumerate(term.cases)
    ]
    return paragraphs + cases


def _usage(story: Story) -> _Usage:
    flags_set: set[str] = set()
    flags_read: set[str] = set()
    vars_written: set[str] = set()
    vars_read: set[str] = set()
    art_used: set[str] = set()

    # The declared starting state writes too: a flag set from the start is set,
    # and a var given a starting value is not stuck at 0.
    flags_set.update(story.initial.flags)
    vars_written.update(name for name, _value in story.initial.vars)

    for scene in story.scenes.values():
        if scene.art is not None:
            art_used.add(scene.art)
        for choice in scene.choices:
            if choice.effect is not None:
                flags_set.update(name for name, _value in choice.effect.set_flags)
                vars_written.update(op.name for op in choice.effect.var_ops)
            for gate in choice.gates:
                flags_read.update(gate.read_flags())
                vars_read.update(gate.read_vars())

    prose = [condition for _what, _scene, condition in _prose_conditions(story)]
    return _Usage(
        flags_set=frozenset(flags_set),
        flags_read=frozenset(flags_read),
        vars_written=frozenset(vars_written),
        vars_read=frozenset(vars_read),
        art_used=frozenset(art_used),
        prose_flags=frozenset(n for c in prose for n in c.read_flags()),
        prose_vars=frozenset(n for c in prose for n in c.read_vars()),
    )


def _surfaced(story: Story) -> DeclaredState:
    """Fold the story's declared addons into the state they put on screen.

    Assumes the declarations resolve (the CLI has already built them); an
    unknown addon name raises the same ``ContentError`` it would at launch.
    """
    shown_vars: set[str] = set()
    shown_flags: set[str] = set()
    for addon in build_addons(story.addons):
        declared = addon.declared_state()
        shown_vars.update(declared.vars)
        shown_flags.update(declared.flags)
    return DeclaredState(tuple(sorted(shown_vars)), flags=tuple(sorted(shown_flags)))


def _write_only_flags(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    # A flag a status bar shows *is* observed -- by the player, not a
    # condition -- and so is one a paragraph's condition reads.
    shown = frozenset(_surfaced(story).flags) | usage.prose_flags
    return [
        Finding(
            Severity.WARNING,
            f"flag {name!r} is set by an effect but no condition ever reads it "
            f"and no addon displays it -- setting it changes nothing",
        )
        for name in sorted(usage.flags_set - usage.flags_read - shown)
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
    shown = frozenset(_surfaced(story).vars) | usage.prose_vars
    return [
        Finding(
            Severity.WARNING,
            f"var {name!r} is written by an effect but no condition reads it and "
            f"no addon displays it -- its value is never observed",
        )
        for name in sorted(usage.vars_written - usage.vars_read - shown)
    ]


def _unsatisfiable_var_gates(story: Story) -> Sequence[Finding]:
    usage = _usage(story)
    findings: list[Finding] = []
    for scene_id in sorted(story.scenes):
        for index, choice in enumerate(story.scenes[scene_id].choices):
            checks = [check for gate in choice.gates for check in gate.var_checks]
            for check in checks:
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
                        scene=scene_id,
                        choice=index,
                    )
                )
    return findings


def _prose_reads_unset(story: Story) -> Sequence[Finding]:
    """Cosmetic conditions naming state nothing ever sets: a typo, most likely.

    The walk does not observe these conditions (they change no transition),
    so this static read is how a misspelt name in one is caught.
    """
    flags, items = _settable(story)
    written = _usage(story).vars_written
    findings: list[Finding] = []
    for what, scene_id, condition in _prose_conditions(story):
        unset = [
            *(f"flag {n!r}" for n in condition.read_flags() if n not in flags),
            *(f"item {n!r}" for n in condition.read_items() if n not in items),
            *(f"var {n!r}" for n in condition.read_vars() if n not in written),
        ]
        for name in dict.fromkeys(unset):
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"{what} reads {name}, which nothing ever sets -- a typo, or "
                    "a renamed one?",
                    scene=scene_id,
                )
            )
    return findings


def _unused_terms(story: Story) -> Sequence[Finding]:
    used = {
        name
        for scene in story.scenes.values()
        for text in (
            scene.text,
            *(paragraph.text for paragraph in scene.paragraphs),
            *(choice.label for choice in scene.choices),
            *(choice.locked for choice in scene.choices if choice.locked),
        )
        for name in term_refs(text)
    }
    return [
        Finding(
            Severity.WARNING,
            f"term {{{term.name}}} is declared in meta.json but no text uses it "
            "-- a renamed term?",
        )
        for term in story.terms
        if term.name not in used
    ]


def _unshowable_locked(story: Story) -> Sequence[Finding]:
    return [
        Finding(
            Severity.WARNING,
            f"scene {scene_id!r} choice {index} has 'locked' text but no 'if', so "
            "the hint can never show (a failing 'when' hides a choice outright)",
            scene=scene_id,
            choice=index,
        )
        for scene_id in sorted(story.scenes)
        for index, choice in enumerate(story.scenes[scene_id].choices)
        if choice.locked is not None and choice.condition is None
    ]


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
    StaticCheck("unsatisfiable-var-gate", _unsatisfiable_var_gates),
    StaticCheck("unsatisfiable-count", _unsatisfiable_counts),
    StaticCheck("unshowable-locked", _unshowable_locked),
    StaticCheck("prose-reads-unset", _prose_reads_unset),
    StaticCheck("unused-term", _unused_terms),
    StaticCheck("unreferenced-art", _unreferenced_art),
    StaticCheck("repeated-prose", repeated_prose),
    StaticCheck("group-broken", group_broken),
    StaticCheck("not-total", lambda story: not_total(story, region_scenes(story))),
    StaticCheck("region", static_findings),
)

#: The built-in checks, in the order their findings appear in a report: the
#: structural readings of the walk first, then the static author lint. A report
#: that has already paid for the walk gets both families; ``STATIC_CHECKS`` is
#: the same lint checks, unadapted, for a caller that has not.
DEFAULT_CHECKS: tuple[Check, ...] = (
    Check("no-ending", _no_ending),
    Check("softlock", _softlocks),
    Check("dead-choice", _dead_choices),
    Check("count-out-of-reach", _counts_out_of_reach),
    Check("ghost-scene", _ghost_scenes),
    Check("truncation", _truncation),
    *(check.as_check() for check in STATIC_CHECKS),
)
