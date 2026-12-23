"""``check_story``: the quick check, the full check, and one region alone.

A story checks one of two ways, chosen by its ``meta.json`` (``"check"``):

- **whole** -- the full check walks every reachable state, as ``--check``
  does, and reports its routes to every ending.
- **regions** -- for a story too large to walk whole: every scene must
  be total on its own or inside a declared region; each region is walked from
  every state it can be entered in; and every scene, choice and ending is
  confirmed reachable by a route the engine replays (or proved dead, or named
  as unconfirmed). Witness files supply routes the search cannot find, and a
  skeleton story (``against``) is the contract each region's outcomes must
  equal.

**One region alone** (``region=ID``, the CLI's ``--region``) is the author's
inner loop on a large story: that region's static checks, its walk, the
reachability of its own scenes, and -- with ``against`` -- its comparison with
its stub. It runs on a story mid-draft: scenes other authors have not written
yet are treated as endings for the run (the answer lists them), so one slice
can be proved while the rest of the story is still unwritten.

Every answer is bounded: the reachability search spends at most
``max_states`` states in total and says what it left unconfirmed, so a check
never hangs an interactive author.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final

from nanorpg.engine.analysis import DEFAULT_CHECKS, STATIC_CHECKS, Report
from nanorpg.engine.analysis import analyze_story as _analyze
from nanorpg.engine.analysis.contracts import as_contract, row_of
from nanorpg.engine.analysis.region_walk import RegionResult
from nanorpg.engine.analysis.regions import declared_regions, members, region_statics
from nanorpg.engine.models import ContentError, Story, ValidationError
from nanorpg.engine.validator import validate
from nanorpg_mcp import stories
from nanorpg_mcp.paging import PAGE_PROBLEMS, counts, page_of, past_the_end
from nanorpg_mcp.playtest import (
    brief_trace,
    route_source,
    trace,
    witnessed_arrivals,
)
from nanorpg_mcp.reading import scene_files, unknown_region
from nanorpg_mcp.results import (
    ArgumentError,
    Result,
    brief,
    content_problems,
    finding_problems,
)
from nanorpg_mcp.scope import Scope, scope_for
from nanorpg_mcp.witnesses import routes_in, witness_paths

__all__ = ["ROUTE_STEPS", "run_check", "verdict"]

#: The checks that need the state-space walk -- everything but the lint, which
#: the quick pass has already run by the time a full check walks.
_WALK_CHECKS = tuple(
    check
    for check in DEFAULT_CHECKS
    if check.name not in {static.name for static in STATIC_CHECKS}
)

#: How many steps of routes a full check gives, shortest routes first (every
#: ending is listed). A small story shows them all; at 180 steps a route, ten
#: of a large one's outweighed the rest of the answer.
ROUTE_STEPS: Final = 150

#: Problem codes of the contract comparison (``against``).
_CONTRACT_PREFIX: Final = "contract-"


def verdict(problems: list[Result]) -> str:
    """One word summing up a problem list: clean, warnings or errors."""
    severities = {p["severity"] for p in problems}
    if "error" in severities:
        return "errors"
    return "warnings" if severities else "clean"


def _skeleton(path: Path) -> Story:
    """The skeleton story at ``path``, read as a contract (art not needed)."""
    try:
        skeleton = as_contract(stories.compose(path))
        validate(skeleton)
    except ContentError as err:
        raise ArgumentError(
            f"the skeleton at {path} does not load: {err}",
            ["Pass against as the path of the skeleton story (its directory)."],
        ) from err
    return skeleton


def _drafted(story: Story) -> tuple[Story, list[str]]:
    """``story`` ready to analyse mid-draft: unwritten scenes become endings.

    Only for checking one region: other authors' scenes may be missing, and a
    region's proof never depends on what lies past its exits. Art is dropped
    too (it never changes what play can do).
    """
    story, missing = stories.drafted(story)
    scenes = {sid: replace(scene, art=None) for sid, scene in story.scenes.items()}
    return replace(story, scenes=scenes, art={}), missing


#: What a regions answer's counts mean.
REGION_LEGEND: Final = (
    "arrival_states: the states a region is entered in, each walked from; "
    "states: the states those walks reached in all; scenes: the region's own "
    "scenes."
)

#: Why a one-region check's reachability counts more scenes than members
#: lists.
REGION_REACH_LEGEND: Final = (
    "reachability counts the region's members and the endings it leads to: "
    "an ending is confirmed with the region but is not a member (it has no "
    "choices to prove), so reachability.scenes can exceed len(members)."
)

#: The same for the two scene tallies of a full regions check.
TALLY_LEGEND: Final = (
    "scenes_total_on_their_own: scenes whose choices can never all be shut, "
    "proved scene by scene; scenes_left_to_regions: the other scenes with "
    "choices, each proved by its region's walk instead (endings, having no "
    "choices, are in neither). reachability counts scenes and choices apart; "
    "its unconfirmed is scenes and choices together."
)


def _region_entry(result: RegionResult, row: str) -> Result:
    """One region's verdict, as a check answer lists it."""
    entry: Result = {"id": result.id}
    if row != result.id:
        entry["row"] = row
    entry.update(
        proven=result.proven,
        arrival_states=result.starts,
        scenes=len(result.members),
        states=result.states,
    )
    return entry


def _reachability(report: Report) -> Result:
    """The reachability tally of a regions report."""
    reach = report.reach
    assert reach is not None
    scenes = reach.scenes & reach.linked
    choices = reach.choices & reach.pairs
    dead = sum(1 for t in reach.dead if isinstance(t, str) or t[0] in reach.scenes)
    tally: Result = {
        "scenes_confirmed": len(scenes),
        "scenes": len(reach.linked),
        "choices_confirmed": len(choices),
        "choices": len(reach.pairs),
        "dead": dead,
        "unconfirmed": len(reach.unconfirmed),
    }
    if reach.exhausted:
        tally["search_stopped"] = (
            "the search spent its budget (max_states) before trying everything; "
            "what it did not try is unconfirmed, not wrong"
        )
    return tally


def run_check(
    base: Path,
    overlays: Sequence[Path],
    depth: str,
    max_states: int,
    region: str | None = None,
    against: Path | None = None,
    witnesses: Sequence[Path] | None = None,
    prefix: str | None = None,
    files: Sequence[str] | None = None,
    page: int | None = None,
) -> Result:
    """Check the story at ``base`` (see the module docstring).

    ``prefix`` and ``files`` narrow the answer -- problems, endings and
    regions -- to one author's slice; the check itself is the same.
    """
    result: Result = {"ok": True, "path": str(base)}
    try:
        story = stories.compose(base, overlays)
    except ContentError as err:
        return {
            **result,
            "depth": depth,
            "verdict": "errors",
            "problems": content_problems(err.problems),
            "next_steps": [
                "The story does not parse yet. Apply each problem's fix, "
                "then run check_story again."
            ],
        }
    if region is not None:
        return _check_region(
            result, story, region, max_states, against, witnesses, page
        )
    result["depth"] = depth
    problems = stories.quick_problems(story)
    scope = scope_for(story, scene_files(base), prefix, files)
    if story.check == "regions":
        result["mode"] = "regions"
    # A regions check proves what it can while other parts are broken (a
    # region whose statics fail is reported unproven); only a graph that does
    # not resolve stops it. A whole walk needs the story sound.
    blocked = (
        bool(stories.graph_problems(story))
        if story.check == "regions"
        else verdict(problems) == "errors"
    )
    if depth == "full" and not blocked:
        if story.check == "regions":
            # A narrowed check proves only its part: the regions entered in
            # it, the reachability of its scenes, and its contract rows.
            part = (
                [r for r in declared_regions(story) if r in scope.scenes]
                if scope.narrowed
                else None
            )
            report = _analyze(
                story,
                max_states=max_states,
                checks=_WALK_CHECKS,
                regions=part,
                witnesses=routes_in(witness_paths(base, witnesses)),
                against=_skeleton(against) if against is not None else None,
                confirm_scenes=scope.scenes if scope.narrowed else None,
                search_budget=max_states,
            )
            # The quick pass ran the lint and the region statics (a narrowed
            # walk repeats its regions' statics: those are dropped).
            problems = _deduped(problems + finding_problems(report.findings))
            _regions_fields(result, story, report)
            _sources(result, base, against, witnesses)
        else:
            report = _analyze(story, max_states=max_states, checks=_WALK_CHECKS)
            walked = finding_problems(report.findings)
            for record in walked:
                if record["code"] == "softlock" and record["scene"] in report.routes:
                    record["route"] = list(report.routes[record["scene"]])
            problems = walked + problems
            result["mode"] = "whole"
            result["reachable_scenes"] = len(report.reachable_scenes)
            if against is not None or witnesses:
                result["note"] = (
                    "against and witnesses apply only to a story whose check "
                    "mode is 'regions'; this story is walked whole, so they "
                    "were not used"
                )
        result.update(
            endings=sorted(report.endings),
            routes={e: list(report.routes[e]) for e in sorted(report.endings)},
            states_explored=report.states_explored,
            truncated=report.truncated,
        )
    if scope.narrowed:
        _narrow(result, scope, story)
        shown = [p for p in problems if scope.holds(p)]
        result["scope"] = scope.describe()
        others = [p for p in problems if p not in shown]
        _elsewhere(result, others)
        # Beside the part's own verdict, so its "clean" is not the story's.
        result = {"verdict_elsewhere": verdict(others), **result}
        problems = shown
    found = verdict(problems)
    result = {"verdict": found, **result}
    steps = _next_steps(depth, found, story, routed=bool(result.get("routes")))
    if "routes" in result:
        result["routes"] = _routes(story, result["routes"], steps)
    result["problems"] = _paged(result, problems, page, steps)
    result["next_steps"] = steps
    return result


def _routes(story: Story, routes: dict[str, list[int]], steps: list[str]) -> Result:
    """The routes to endings that fit in :data:`ROUTE_STEPS`, shortest first
    (one always does), readably; ``steps`` says how to get the others."""
    given: list[str] = []
    spent = 0
    for ending in sorted(routes, key=lambda e: len(routes[e])):
        spent += len(routes[ending])
        if given and spent > ROUTE_STEPS:
            break
        given.append(ending)
    if len(given) < len(routes):
        steps.append(
            f"routes gives the shortest {len(given)} of {len(routes)}: "
            "play_path with to=<an ending's id> finds and plays the way to "
            "any other."
        )
    return {
        ending: {"choices": routes[ending], "through": trace(story, routes[ending])}
        for ending in sorted(given)
    }


#: How many problems outside a narrowed answer it names, briefly.
ELSEWHERE_SHOWN: Final = 10


def _elsewhere(result: Result, others: list[Result]) -> None:
    """Count the problems outside a narrowed answer, and name the first few."""
    errors = sum(p["severity"] == "error" for p in others)
    result["errors_elsewhere"] = errors
    result["warnings_elsewhere"] = len(others) - errors
    if others:
        result["elsewhere"] = [brief(p) for p in others[:ELSEWHERE_SHOWN]]


def _deduped(problems: list[Result]) -> list[Result]:
    """``problems`` with exact repeats dropped, the first of each kept."""
    seen: set[tuple[object, ...]] = set()
    kept: list[Result] = []
    for record in problems:
        key = (
            record["code"],
            record.get("scene"),
            record.get("choice"),
            record["message"],
        )
        if key not in seen:
            seen.add(key)
            kept.append(record)
    return kept


def _paged(
    result: Result, problems: list[Result], page: int | None, steps: list[str]
) -> list[Result]:
    """One page of ``problems``; a long list also gets counts by code."""
    number = page or 1
    shown, note = page_of(problems, number, PAGE_PROBLEMS)
    if number > note["pages"]:
        raise past_the_end(number, note["pages"], "these problems")
    if note["pages"] > 1:
        result["page"] = note
        result["problem_counts"] = counts(problems)
        if number < note["pages"]:
            steps.insert(
                0,
                f"Problems page {number} of {note['pages']}: call check_story "
                f"again with page={number + 1} (same arguments) for more, or "
                "narrow with prefix/files.",
            )
    return shown


def _narrow(result: Result, scope: Scope, story: Story) -> None:
    """Keep the endings, routes and regions of a full answer in ``scope``."""
    if "endings" in result:
        result["endings"] = [e for e in result["endings"] if e in scope.scenes]
        result["routes"] = {
            e: route for e, route in result["routes"].items() if e in scope.scenes
        }
    if "regions" in result:
        regions = result["regions"]
        regions["in_scope"] = regions.pop("declared")
        regions["declared"] = len(declared_regions(story))


def _sources(
    result: Result,
    base: Path,
    against: Path | None,
    witnesses: Sequence[Path] | None,
) -> None:
    """Name the witness files and skeleton a regions check used."""
    result["witnesses"] = [str(p) for p in witness_paths(base, witnesses)]
    if against is not None:
        result["against"] = str(against)


def _regions_fields(result: Result, story: Story, report: Report) -> None:
    """The regions-mode facts of a full check."""
    unproven = [
        _region_entry(r, row_of(story, r.id)) for r in report.regions if not r.proven
    ]
    result["regions"] = {
        "declared": len(report.regions),
        "proven": len(report.regions) - len(unproven),
        "not_proven": unproven,
    }
    result["scenes_total_on_their_own"] = report.scenes_total
    result["scenes_left_to_regions"] = report.scenes_by_region
    result["legend"] = f"{TALLY_LEGEND} Per region, {REGION_LEGEND}"
    result["reachability"] = _reachability(report)


def _and_endings(story: Story, inside: frozenset[str]) -> frozenset[str]:
    """``inside`` and the endings it leads to: a region's ending is no member
    (it cannot strand anyone), but it is still the region's to confirm."""
    return inside | {
        c.goto
        for sid in inside
        for c in story.scenes[sid].choices
        if c.goto in story.scenes and not story.scenes[c.goto].choices
    }


def _check_region(
    result: Result,
    story: Story,
    region: str,
    max_states: int,
    against: Path | None,
    witnesses: Sequence[Path] | None,
    page: int | None = None,
) -> Result:
    """Check one region alone: statics, walk, its scenes' reachability, and
    (with ``against``) its stub contract."""
    base = Path(result["path"])
    story = replace(story, check="regions")
    declared = declared_regions(story)
    if region not in declared:
        planned = against is not None and region in declared_regions(_skeleton(against))
        raise unknown_region(region, sorted(declared), planned)
    drafted, unwritten = _drafted(story)
    try:
        validate(drafted)
    except ValidationError as err:
        problems = content_problems(err.problems, drafted)
        return {
            **result,
            "mode": "regions",
            "verdict": "errors",
            "problems": problems,
            "next_steps": ["Fix these first (each has a fix), then check again."],
        }
    skeleton = _skeleton(against) if against is not None else None
    recorded = routes_in(witness_paths(base, witnesses))
    report = _analyze(
        drafted,
        max_states=max_states,
        regions=[region],
        witnesses=recorded,
        against=skeleton,
        confirm_scenes=_and_endings(drafted, members(drafted, region)),
        search_budget=max_states,
    )
    [checked] = report.regions
    row = row_of(story, region)
    entry = _region_entry(checked, row)
    entry["legend"] = f"{REGION_LEGEND} {REGION_REACH_LEGEND}"
    entry["members"] = sorted(checked.members)
    entry["reads"] = list(checked.reads)
    entry["exits"] = list(checked.exits)
    every = finding_problems(report.findings)
    # A witness refused outside the region is not this region's problem.
    problems = [
        p
        for p in every
        if p["code"] != "witness-broken" or p.get("scene") in checked.members
    ]
    result.update(mode="regions", region=entry)
    if skeleton is not None:
        result["contract"] = _contract(problems, row, skeleton)
    result["reachability"] = _reachability(report)
    assert report.reach is not None
    route = report.reach.routes.get(region)
    if route is not None:
        result["route_to_entry"] = list(route)
        result["route_to_entry_from"] = route_source(route, recorded)
        result["route_to_entry_through"] = brief_trace(drafted, route)
    [statics] = region_statics(drafted, [region])
    if statics.entered and statics.starts:
        result["arrivals_witnessed"] = _arrivals_witnessed(
            witnessed_arrivals(drafted, statics, recorded), statics.starts
        )
    if len(every) > len(problems):
        result["witnesses_broken_elsewhere"] = len(every) - len(problems)
    result["states_explored"] = report.states_explored
    result["truncated"] = report.truncated
    if unwritten:
        result["unwritten_scenes_treated_as_endings"] = unwritten
    _sources(result, base, against, witnesses)
    found = verdict(problems)
    steps = _region_next_steps(found, region, problems, result)
    result = {"verdict": found, **result}
    result["problems"] = _paged(result, problems, page, steps)
    result["next_steps"] = steps
    return result


#: How many arrival states, and labels per arrival, an answer names.
ARRIVALS_NAMED: Final = 20
LABELS_PER_ARRIVAL: Final = 3


def _arrivals_witnessed(
    arriving: dict[int, list[tuple[str, list[int]]]], starts: int
) -> Result:
    """Which arrival states the saved witnesses enter the region in."""
    named = sorted(arriving)[:ARRIVALS_NAMED]
    missing = [n for n in range(starts) if n not in arriving][:ARRIVALS_NAMED]
    return {
        "witnessed": len(arriving),
        "arrival_states": starts,
        "by_arrival": {
            str(n): sorted({label for label, _way in arriving[n]})[:LABELS_PER_ARRIVAL]
            for n in named
        },
        "not_witnessed": missing,
        "note": (
            "play_path(from_region=<this region>, arrival=N) shows arrival N "
            "and, when a witness enters in it, that witness's route to the "
            "entry: a real route to build a new witness on"
        ),
    }


def _contract(problems: list[Result], row: str, skeleton: Story) -> str:
    """One sentence on how the region's row compares with its stub."""
    if row not in {row_of(skeleton, r) for r in declared_regions(skeleton)}:
        return (
            f"the skeleton has no region '{row}': it is new work, so there is "
            "nothing to compare"
        )
    if any(p["code"].startswith(_CONTRACT_PREFIX) for p in problems):
        return f"row '{row}' differs from the skeleton's stub (see problems)"
    return f"row '{row}' matches the skeleton's stub exactly"


def _region_next_steps(
    found: str, region: str, problems: list[Result], result: Result
) -> list[str]:
    """What to do after checking one region."""
    if found == "clean":
        steps = [
            f"Region '{region}' is proven. Run check_story with depth='full' "
            "and no region to check the whole story."
        ]
    else:
        steps = [
            "Fix each problem (each has a fix), then run check_story with "
            f"region='{region}' again."
        ]
    if "route_to_entry" in result:
        steps.append(
            "To read the region as a player: play_path with choices="
            "route_to_entry, then add choice indices one at a time."
        )
    if "witnesses_broken_elsewhere" in result or any(
        p["code"] == "witness-broken" for p in problems
    ):
        steps.append(
            "Recorded witness routes that pass through changed scenes no "
            "longer replay: repair_witnesses re-routes them through the new "
            "scenes."
        )
    return steps


def _next_steps(depth: str, found: str, story: Story, routed: bool) -> list[str]:
    """What to do after a check, given how deep it went and what it found."""
    if found == "errors":
        return ["Fix every error (each problem has a fix), then run check_story again."]
    if depth == "quick":
        steps = ["Run check_story with depth='full' to prove every path works."]
        if story.check == "regions":
            steps.append(
                "On a large story, check the region you are writing first: "
                "check_story with region=<its entry scene id> is fast."
            )
    elif routed:
        steps = [
            "Read a route as a player would: call play_path with choices set to "
            "a route's choices (each reaches the ending it is listed under)."
        ]
    else:
        steps = [
            "Read it as a player would: play_path with to=<a scene id> finds "
            "the way there and shows its screen."
        ]
    if found == "warnings":
        steps.insert(0, "Review the warnings; each is likely a mistake but legal.")
    return steps
