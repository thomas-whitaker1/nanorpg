"""State-aware structural analysis of a story, for authors.

Where :mod:`nanorpg.engine.validator` checks the *static* graph (every ``goto``
resolves, art exists, no orphan scenes), this package walks the reachable
**state space** -- following conditions and effects exactly as the play loop
would -- to catch problems that only show up once flags, inventory, and vars are
taken into account: no reachable ending, soft-locks, dead choices, and ghost
scenes. Alongside those it runs a static *author lint* over the model itself,
for mistakes that are silent rather than structural -- state written and never
read back, a gate no effect can ever open, art nothing names.

It is split into a single shared traversal (:mod:`walk`) and a registry of
pluggable checks (:mod:`checks`) assembled into a :class:`Report` (:mod:`report`).
A custom check is composed in via ``analyze_story(story, checks=...)`` -- the
walk and the report never change.

The two entry points differ in what they are willing to pay. ``analyze_story``
walks and then runs everything, which is ``nanorpg --check``. ``lint_story``
runs only ``STATIC_CHECKS`` -- the author lint, which reads the story alone --
and so is instant on a story whose state space takes seconds; that is what
``nanorpg --validate`` runs after the validator. Both are offline authoring
aids, never imported by the play loop.
"""

from __future__ import annotations

from nanorpg.engine.analysis.checks import (
    DEFAULT_CHECKS,
    STATIC_CHECKS,
    Check,
    Finding,
    Severity,
    StaticCheck,
)
from nanorpg.engine.analysis.report import (
    Report,
    analyze_story,
    format_findings,
    format_report,
    lint_story,
)
from nanorpg.engine.analysis.walk import (
    DEFAULT_MAX_STATES,
    PROGRESS_EVERY,
    WalkProgress,
    WalkResult,
    walk_states,
)

__all__ = [
    "DEFAULT_CHECKS",
    "DEFAULT_MAX_STATES",
    "PROGRESS_EVERY",
    "STATIC_CHECKS",
    "Check",
    "Finding",
    "Report",
    "Severity",
    "StaticCheck",
    "WalkProgress",
    "WalkResult",
    "analyze_story",
    "format_findings",
    "format_report",
    "lint_story",
    "walk_states",
]
