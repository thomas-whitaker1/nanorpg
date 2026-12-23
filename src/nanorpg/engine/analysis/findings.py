"""What a check reports, and the two shapes a check comes in.

Kept apart from :mod:`.checks` so the modules that hold the walk-free proofs
can produce :class:`Finding` s without importing the registry that
lists them. :mod:`.checks` re-exports everything here.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

from nanorpg.engine.analysis.walk import WalkResult
from nanorpg.engine.models import Story

__all__ = ["Check", "Finding", "Severity", "StaticCheck"]


class Severity(Enum):
    """Whether a finding makes a story unfinishable or is just worth a look."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    """One structural problem, named for the author who must act on it.

    ``code`` is the kind of finding -- the name of the check that produced it,
    stamped by the report when the check leaves it empty. ``scene`` and
    ``choice`` (a 0-based authored index) locate it when it concerns one spot,
    so a consumer can point there without parsing the message. ``state`` is
    the valuation a walk-free check found the problem in, as ``(what,
    value)`` pairs (``("var gold", "below 2 (e.g. 1)")``), when it has one;
    ``route`` the authored choice indices that lead to it from there.
    ``scenes`` names every scene a finding about several concerns (``scene``
    is then the first), so each of their authors can be shown it.
    """

    severity: Severity
    message: str
    code: str = ""
    scene: str | None = None
    choice: int | None = None
    state: tuple[tuple[str, str], ...] = ()
    route: tuple[int, ...] = ()
    scenes: tuple[str, ...] = ()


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
