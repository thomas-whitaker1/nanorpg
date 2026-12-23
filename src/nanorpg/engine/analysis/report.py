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

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from nanorpg.engine.analysis.checks import (
    DEFAULT_CHECKS,
    STATIC_CHECKS,
    Check,
    Finding,
    Severity,
    StaticCheck,
)
from nanorpg.engine.analysis.contracts import compare_contracts, row_of
from nanorpg.engine.analysis.domains import exclusives, never_set, var_facts
from nanorpg.engine.analysis.reach import Reach, confirm, reach_findings
from nanorpg.engine.analysis.region_walk import RegionResult, check_regions
from nanorpg.engine.analysis.regions import REGION_STARTS_NOTE, region_scenes
from nanorpg.engine.analysis.totality import scene_gap
from nanorpg.engine.analysis.walk import DEFAULT_MAX_STATES, WalkProgress, walk_states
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
    ``routes`` maps each dead-end scene (every ending, and any soft-lock) to the
    shortest list of authored choice indices that reaches it.
    ``errors`` are findings that make a story unfinishable and ``warnings`` are
    likely authoring mistakes, both derived from finding severity. ``ok`` is true
    when there are no errors. ``mode`` is how the story was proved: ``whole``
    (one walk of every reachable state) or ``regions`` (see
    :func:`analyze_story`).

    A ``regions`` report also carries ``regions`` (one :class:`RegionResult`
    each), ``focus`` (the regions asked for, when only some were), and the
    totality tally: ``scenes_total`` scenes with choices total on their own,
    ``scenes_by_region`` left to region walks, ``scenes_not_total`` neither
    (each a ``not-total`` finding). Its ``reachable_scenes``, ``endings`` and
    ``routes`` are those confirmed by a route the real engine replayed.
    """

    reachable_scenes: frozenset[str]
    endings: frozenset[str]
    states_explored: int
    truncated: bool
    findings: tuple[Finding, ...]
    routes: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    mode: str = "whole"
    regions: tuple[RegionResult, ...] = ()
    focus: tuple[str, ...] = ()
    scenes_total: int = 0
    scenes_by_region: int = 0
    scenes_not_total: int = 0
    reach: Reach | None = None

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
    on_progress: Callable[[WalkProgress], None] | None = None,
    regions: Sequence[str] | None = None,
    witnesses: Sequence[tuple[str, Sequence[int]]] = (),
    against: Story | None = None,
    confirm_scenes: Collection[str] | None = None,
    search_budget: int | None = None,
) -> Report:
    """Walk the reachable state space of ``story`` and run ``checks`` over it.

    Assumes the graph already validates (every ``goto`` resolves); run
    :func:`nanorpg.engine.validator.validate` first. ``max_states`` bounds the
    walk so an unbounded counter cannot hang it. Pass ``checks`` to add or
    replace structural checks without touching the walk. ``on_progress`` is
    passed to :func:`~nanorpg.engine.analysis.walk.walk_states` for a caller
    that wants to show a long walk moving.

    A story whose ``meta.json`` says ``"check": "regions"`` is not walked
    whole. It is proved piece by piece (``docs/design/compositional-check.md``):
    the static checks among ``checks`` (matched by name -- a walk check has no
    whole walk to read, so the others are left out), then every declared
    region's walk from its arrival states, each bounded by ``max_states``.
    ``regions`` narrows that to the regions named: their static findings and
    walks only, nothing else. Without it, every scene, choice and ending then
    gets a reachability verdict (:mod:`.reach`), starting from ``witnesses``
    -- ``(label, route)`` pairs of choice indices from the start. ``against``
    is a skeleton story whose regions are stub contracts: each region's
    summary must equal its stub's (:mod:`.contracts`); with ``regions``, only
    their rows are compared. ``confirm_scenes``, with ``regions``, gives those
    scenes reachability verdicts too (by default a narrowed run gives none).
    ``search_budget`` bounds the reachability search's work in total (see
    :func:`.reach.confirm`).
    """
    if story.check == "regions":
        report = _regions_report(
            story,
            checks,
            max_states,
            regions,
            witnesses,
            confirm_scenes=confirm_scenes,
            search_budget=search_budget,
        )
        if against is None:
            return report
        only = None if regions is None else {row_of(story, r) for r in regions}
        contract = tuple(
            compare_contracts(story, against, max_states=max_states, only=only)
        )
        return replace(report, findings=report.findings + contract)
    walk = walk_states(story, max_states=max_states, on_progress=on_progress)
    findings = tuple(
        _stamped(finding, check.name)
        for check in checks
        for finding in check.run(story, walk)
    )
    endings = frozenset(
        scene_id for scene_id in walk.dead_ends if not story.scenes[scene_id].choices
    )
    return Report(
        reachable_scenes=walk.reachable,
        endings=endings,
        states_explored=walk.states_explored,
        truncated=walk.truncated,
        findings=findings,
        routes=walk.routes,
    )


def _regions_report(
    story: Story,
    checks: Sequence[Check],
    max_states: int,
    focus: Sequence[str] | None,
    witnesses: Sequence[tuple[str, Sequence[int]]] = (),
    *,
    confirm_scenes: Collection[str] | None = None,
    search_budget: int | None = None,
) -> Report:
    """The report for a story checked region by region (see :func:`analyze_story`)."""
    results, statics, walked = check_regions(story, max_states=max_states, only=focus)
    findings: tuple[Finding, ...] = ()
    if focus is None:
        wanted = {check.name for check in checks}
        # The region statics were just computed for the walks; reuse them.
        lint = [c for c in STATIC_CHECKS if c.name in wanted and c.name != "region"]
        findings = lint_story(story, checks=lint)
        if "region" in wanted:
            findings += tuple(_stamped(f, "region") for f in statics)
    else:
        findings = statics
    inside = region_scenes(story)
    facts, groups, unset = var_facts(story), exclusives(story), never_set(story)
    gaps = {
        sid
        for sid, scene in story.scenes.items()
        if scene_gap(scene, facts, groups, unset) is not None
    }
    choosing = {sid for sid, scene in story.scenes.items() if scene.choices}
    reach: Reach | None = None
    found: tuple[Finding, ...] = ()
    if focus is None or confirm_scenes is not None:
        proved = [
            f.scene if f.choice is None else (f.scene, f.choice)
            for f in walked
            if f.code in ("ghost-scene", "dead-choice") and f.scene is not None
        ]
        reach = confirm(
            story,
            max_states=max_states,
            witnesses=witnesses,
            dead=proved,
            only=None if focus is None else confirm_scenes,
            budget=search_budget,
        )
        found = tuple(reach_findings(story, reach))
    return Report(
        reachable_scenes=frozenset(reach.scenes) if reach else frozenset(),
        endings=frozenset(reach.endings) if reach else frozenset(),
        routes=dict(reach.endings) if reach else {},
        states_explored=sum(r.states for r in results) + (reach.states if reach else 0),
        truncated=any(r.truncated for r in results) or bool(reach and reach.truncated),
        reach=reach,
        findings=findings + walked + found,
        mode="regions",
        regions=results,
        focus=tuple(focus or ()),
        scenes_total=len(choosing - gaps),
        scenes_by_region=len(gaps & inside),
        scenes_not_total=len(gaps - inside),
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
    return tuple(
        _stamped(finding, check.name)
        for check in checks
        for finding in check.run(story)
    )


def _stamped(finding: Finding, code: str) -> Finding:
    """``finding`` with its ``code`` defaulted to the name of the check that
    raised it, so a check need not repeat its own name on every finding."""
    return finding if finding.code else replace(finding, code=code)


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
    if report.mode == "regions":
        return _format_regions(report)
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


def _format_regions(report: Report) -> str:
    """The text of a ``regions``-mode report."""
    if report.focus:
        lines = [_region_line(r) for r in report.regions]
    else:
        lines = [
            f"mode: regions  |  scenes total on their own: {report.scenes_total}  |  "
            f"regions: {len(report.regions)}  |  states explored: "
            f"{report.states_explored}",
            f"left to region checks: {report.scenes_by_region} scenes  |  not total: "
            f"{report.scenes_not_total}",
        ]
        unproven = [r.id for r in report.regions if not r.proven]
        proven = len(report.regions) - len(unproven)
        tally = f"regions: {proven} proven"
        if unproven:
            tally += f", {len(unproven)} unproven ({', '.join(unproven)})"
        lines.append(tally)
        if report.regions:
            widest = max(report.regions, key=lambda r: (r.starts, r.states))
            note = (
                " -- wide: it reads a lot on arrival"
                if widest.starts > REGION_STARTS_NOTE
                else ""
            )
            scenes = len(widest.members)
            lines.append(
                f"  widest: {widest.id} ({widest.starts} arrival states, "
                f"{scenes} scene{'' if scenes == 1 else 's'}, "
                f"{widest.states} states){note}"
            )
        lines += _reach_lines(report)
    findings = format_findings(report.findings)
    lines.append(findings if findings else "no structural problems found.")
    return "\n".join(lines)


def _reach_lines(report: Report) -> list[str]:
    """The reachability tally of a ``regions`` report."""
    reach = report.reach
    assert reach is not None
    dead = sum(1 for t in reach.dead if isinstance(t, str) or t[0] in reach.scenes)
    lines = [
        f"reachability: {len(reach.scenes)}/{len(reach.linked)} scenes and "
        f"{len(reach.choices)}/{len(reach.pairs)} choices confirmed, {dead} dead, "
        f"{len(reach.unconfirmed)} unconfirmed",
        f"endings confirmed: {len(report.endings)}",
    ]
    if report.endings:
        lines.append("endings: " + ", ".join(sorted(report.endings)))
    return lines


def _region_line(result: RegionResult) -> str:
    """One region, for a run that asked for it by name."""
    verdict = "proven" if result.proven else "NOT proven"
    reads = ", ".join(result.reads) if result.reads else "nothing"
    exits = ", ".join(result.exits) if result.exits else "none (runs to its endings)"
    return (
        f"region {result.id}: {verdict}  |  {result.starts} arrival states  |  "
        f"{len(result.members)} scenes  |  {result.states} states\n"
        f"  reads: {reads}  |  exits: {exits}"
    )
