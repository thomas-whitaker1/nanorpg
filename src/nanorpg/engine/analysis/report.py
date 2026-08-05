"""Assemble a walk plus its checks into an author-facing report.

:func:`analyze_story` orchestrates the two halves -- one shared walk
(:mod:`nanorpg.engine.analysis.walk`), then a sequence of checks
(:mod:`nanorpg.engine.analysis.checks`) -- into a :class:`Report`. The report
carries descriptive facts about the story plus the checks' findings; it derives
errors/warnings from finding severity and is unaware of any specific check.

:func:`lint_story` is the walk-free half of that: it runs only the checks that
read the story alone, and so returns findings rather than a :class:`Report`.
Facts like ``states_explored`` are answers the walk gives, and a run that never
walked has none -- reporting them as zero would be a measurement it did not
make. Both renderings share :func:`format_findings`, so the two cannot drift.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from nanorpg.engine.analysis.checks import (
    DEFAULT_CHECKS,
    STATIC_CHECKS,
    Check,
    Finding,
    Severity,
    StaticCheck,
)
from nanorpg.engine.analysis.walk import DEFAULT_MAX_STATES, walk_states
from nanorpg.engine.models import Story

__all__ = [
    "Report",
    "analyze_story",
    "format_findings",
    "format_report",
    "lint_story",
]


@dataclass(frozen=True)
class Report:
    """The outcome of :func:`analyze_story`.

    ``reachable_scenes``, ``endings``, ``states_explored``, and ``truncated`` are
    descriptive facts about the walk; ``findings`` are the checks' results.
    ``errors`` are findings that make a story unfinishable and ``warnings`` are
    likely authoring mistakes, both derived from finding severity. ``ok`` is true
    when there are no errors.
    """

    reachable_scenes: frozenset[str]
    endings: frozenset[str]
    states_explored: int
    truncated: bool
    findings: tuple[Finding, ...]

    @property
    def errors(self) -> list[str]:
        return [f.message for f in self.findings if f.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[str]:
        return [f.message for f in self.findings if f.severity is Severity.WARNING]

    @property
    def ok(self) -> bool:
        """True when the story has no errors (warnings are allowed)."""
        return not self.errors


def analyze_story(
    story: Story,
    *,
    max_states: int = DEFAULT_MAX_STATES,
    checks: Sequence[Check] = DEFAULT_CHECKS,
) -> Report:
    """Walk the reachable state space of ``story`` and run ``checks`` over it.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first. ``max_states`` bounds the
    walk so an unbounded counter cannot hang it. Pass ``checks`` to add or
    replace structural checks without touching the walk.
    """
    walk = walk_states(story, max_states=max_states)
    findings = tuple(finding for check in checks for finding in check.run(story, walk))
    endings = frozenset(
        scene_id for scene_id in walk.dead_ends if not story.scenes[scene_id].choices
    )
    return Report(
        reachable_scenes=walk.reachable,
        endings=endings,
        states_explored=walk.states_explored,
        truncated=walk.truncated,
        findings=findings,
    )


def lint_story(
    story: Story, *, checks: Sequence[StaticCheck] = STATIC_CHECKS
) -> tuple[Finding, ...]:
    """Run the story-only checks over ``story``, without walking anything.

    The cheap half of :func:`analyze_story`: every check here is a pass over the
    model, so this stays instant on a story whose state space takes seconds to
    explore. Assumes the graph already validates, and that any declared addons
    resolve -- run :func:`nanorpg.engine.validator.validate` and
    :func:`~nanorpg.engine.extensions.build_addons` first, as the CLI does.
    """
    return tuple(finding for check in checks for finding in check.run(story))


def format_findings(findings: Sequence[Finding]) -> str:
    """Render ``findings`` as indented, ASCII-only lines; ``""`` if there are none.

    Errors lead, then warnings, so the problems that make a story unfinishable
    are read first.
    """
    lines = [
        f"  ERROR: {f.message}" for f in findings if f.severity is Severity.ERROR
    ] + [f"  warning: {f.message}" for f in findings if f.severity is Severity.WARNING]
    return "\n".join(lines)


def format_report(report: Report) -> str:
    """Render ``report`` as an author-facing, ASCII-only block of text."""
    lines: list[str] = []
    lines.append(
        f"reachable scenes: {len(report.reachable_scenes)}  |  "
        f"endings reached: {len(report.endings)}  |  "
        f"states explored: {report.states_explored}"
    )
    if report.endings:
        lines.append("endings: " + ", ".join(sorted(report.endings)))

    findings = format_findings(report.findings)
    lines.append(findings if findings else "no structural problems found.")
    return "\n".join(lines)
