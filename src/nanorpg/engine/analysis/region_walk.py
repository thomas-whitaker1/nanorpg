"""Region walks: prove a region cannot strand the player.

For each region whose static checks pass (:mod:`.regions`), build its
**sub-story** -- the members, unchanged, plus one choice-less stub per exit --
and walk it with the ordinary compiled walk (:func:`~.walk.run_plan`) from
every arrival state at once. All of the walk's folds apply inside, computed on the
sub-story. What the walk finds:

- a member with choices reached with none offered: ``region-softlock``, with
  the arrival state and the in-region route;
- a walk that hit the budget: ``region-truncated``, and the region is
  unproven;
- members (and their choices) never reached (offered) from any arrival:
  dead, because the arrivals over-approximate every visit play can make. They
  are reported with the existing ``ghost-scene`` and ``dead-choice`` codes,
  naming the region that proves it.

The soundness argument is section 5.6 of ``docs/design/compositional-check.md``:
if every scene with choices is total (the lint) or a member of a region that is
proven here with no ``region-softlock``, play can never reach a soft-lock.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from nanorpg.engine.analysis.domains import FLAG, ITEM, ONCE
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.analysis.regions import (
    Arrival,
    RegionStatics,
    region_statics,
)
from nanorpg.engine.analysis.walk import (
    DEFAULT_MAX_STATES,
    WalkResult,
    compile_plan,
    run_plan,
)
from nanorpg.engine.models import Scene, Story
from nanorpg.engine.validator import reachable_scenes

__all__ = ["RegionResult", "check_regions"]


@dataclass(frozen=True)
class RegionResult:
    """What checking one region found.

    ``starts`` arrival states, ``states`` explored by its walk (0 when it was
    not walked). ``proven`` is true when its static checks passed and its walk
    finished: then any soft-lock play can reach inside it is among its
    findings. ``reads`` are its declared reads (``flag x``, ``var y``...),
    ``exits`` its exits; ``truncated`` is true when its walk hit the budget.
    """

    id: str
    members: frozenset[str]
    starts: int
    states: int
    proven: bool
    reads: tuple[str, ...] = ()
    exits: tuple[str, ...] = ()
    truncated: bool = False


def _sub_story(story: Story, statics: RegionStatics) -> Story:
    """The region alone: its members, and a choice-less stub per way out.

    A way out is an exit, or an ending a member leads to (never a member: see
    :func:`~.regions.members`); either way the walk stops there.
    """
    scenes: dict[str, Scene] = {m: story.scenes[m] for m in sorted(statics.inside)}
    outside = {
        choice.goto
        for m in statics.inside
        for choice in story.scenes[m].choices
        if choice.goto in story.scenes and choice.goto not in statics.inside
    }
    for way_out in sorted(outside | set(statics.region.exits)):
        scenes[way_out] = Scene(way_out, "")
    return Story(story.title, statics.entry, scenes, {})


def _walk(
    story: Story, statics: RegionStatics, arrivals: Sequence[Arrival], max_states: int
) -> WalkResult:
    plan = compile_plan(_sub_story(story, statics))
    starts = [
        plan.encode(
            statics.entry,
            flags=[n for k, n in a.bits if k == FLAG],
            items=[n for k, n in a.bits if k == ITEM],
            consumed=[n for k, n in a.bits if k == ONCE],
            vars=a.values,
        )
        for a in arrivals
    ]
    return run_plan(plan, starts, max_states=max_states)


def _softlocks(
    story: Story,
    statics: RegionStatics,
    arrivals: Sequence[Arrival],
    walk: WalkResult,
) -> list[Finding]:
    findings: list[Finding] = []
    for scene_id in sorted(walk.dead_ends & statics.inside):
        if not story.scenes[scene_id].choices:
            continue  # an ending, not a soft-lock
        arrival = arrivals[walk.origins.get(scene_id, 0)]
        route = walk.routes[scene_id]
        when = arrival.describe(statics.live.bits)
        arriving = f"arriving when {when}" if when else "arriving"
        stuck = (
            f"choices {list(route)} lead to {scene_id!r}, where nothing is offered"
            if route
            else f"nothing is offered at {scene_id!r} itself"
        )
        findings.append(
            Finding(
                Severity.WARNING,
                f"region {statics.entry!r}: {arriving}, {stuck}. This arrival "
                "state may not be reachable in play; if it "
                'is not, rule it out: tighten the region\'s "assume" (the scenes '
                "that lead here must then guarantee it), or declare a group.",
                code="region-softlock",
                scene=scene_id,
                state=arrival.state(statics.live.bits),
                route=route,
            )
        )
    return findings


def _dead(
    story: Story,
    statics: RegionStatics,
    walk: WalkResult,
    linked: frozenset[str],
    reported: set[tuple[str, int | None]],
) -> list[Finding]:
    """Members (and their choices) no arrival reaches (offers): dead in play."""
    findings: list[Finding] = []
    why = f"no arrival at region {statics.entry!r} reaches it"
    for scene_id in sorted(statics.inside & linked):
        if scene_id not in walk.reachable:
            if (scene_id, None) not in reported:
                reported.add((scene_id, None))
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene '{scene_id}' is linked in the graph but never "
                        f"reached in play -- {why}",
                        code="ghost-scene",
                        scene=scene_id,
                    )
                )
            continue
        for index, choice in enumerate(story.scenes[scene_id].choices):
            if (scene_id, index) in walk.selectable or (scene_id, index) in reported:
                continue
            reported.add((scene_id, index))
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"scene '{scene_id}' choice {index} ({choice.label!r}) can never "
                    f"be selected -- no arrival at region {statics.entry!r} "
                    "offers it",
                    code="dead-choice",
                    scene=scene_id,
                    choice=index,
                )
            )
    return findings


def _reads(statics: RegionStatics) -> tuple[str, ...]:
    region = statics.region
    return (
        *(f"flag {n}" for n in region.reads_flags),
        *(f"item {n}" for n in region.reads_items),
        *(f"var {n}" for n in region.reads_vars),
    )


def check_regions(
    story: Story,
    *,
    max_states: int = DEFAULT_MAX_STATES,
    only: Iterable[str] | None = None,
) -> tuple[tuple[RegionResult, ...], tuple[Finding, ...], tuple[Finding, ...]]:
    """Check every declared region (or ``only`` those): statics, then walks.

    Returns the per-region results, the static findings, and the walk
    findings. ``max_states`` bounds each region's walk (the sum over its
    arrival states). Assumes the graph validates.
    """
    linked = frozenset(reachable_scenes(story))
    results: list[RegionResult] = []
    statics_found: list[Finding] = []
    walked: list[Finding] = []
    reported: set[tuple[str, int | None]] = set()
    # Grouped by contract row (a venue's beats together), then by id.
    ordered = sorted(
        region_statics(story, only), key=lambda s: (s.region.row or s.entry, s.entry)
    )
    for statics in ordered:
        statics_found += statics.findings
        info = (_reads(statics), statics.region.exits)
        if statics.proof_void:
            results.append(
                RegionResult(
                    statics.entry, statics.inside, statics.starts, 0, False, *info
                )
            )
            continue
        arrivals = list(statics.arrivals(story))
        if not arrivals:
            # Nothing can arrive: nothing inside is ever visited.
            empty = WalkResult(frozenset(), frozenset(), frozenset(), 0, False)
            walked += _dead(story, statics, empty, linked, reported)
            results.append(
                RegionResult(statics.entry, statics.inside, 0, 0, True, *info)
            )
            continue
        walk = _walk(story, statics, arrivals, max_states)
        walked += _softlocks(story, statics, arrivals, walk)
        if walk.truncated:
            walked.append(
                Finding(
                    Severity.WARNING,
                    f"region {statics.entry!r}: its walk stopped after "
                    f"{walk.states_explored} states, so it is not proven. Raise "
                    "--max-states, or narrow what it reads on arrival.",
                    code="region-truncated",
                    scene=statics.entry,
                )
            )
        else:
            walked += _dead(story, statics, walk, linked, reported)
        results.append(
            RegionResult(
                statics.entry,
                statics.inside,
                len(arrivals),
                walk.states_explored,
                not walk.truncated,
                *info,
                truncated=walk.truncated,
            )
        )
    return tuple(results), tuple(statics_found), tuple(walked)
