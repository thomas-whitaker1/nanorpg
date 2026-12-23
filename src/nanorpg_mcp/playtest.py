"""Play a story along a list of choices and show what the player sees.

The checkers prove a story is *sound*; they cannot show whether it *reads*
well, or whether a gate opens when the author meant it to. :func:`play` walks
the real state machine -- the engine's own ``available_choices`` and
``commit_choice``, the story's declared addons -- along a list of authored
choice indices, and reports each step and the screen the player ends up on.

It is stateless by design: every call replays from the start. A session
handle would make the server hold per-client state, which nothing else here
does; replaying is cheap (a route is tens of steps) and makes every answer
reproducible from its arguments alone. Steps are *authored* indices -- the
numbers ``read_scene`` and the overview print -- never on-screen positions, so
a route survives a gated choice appearing above it, as ``--replay`` does.
"""

from __future__ import annotations

import io
import itertools
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.analysis.domains import FLAG, ITEM, ONCE
from nanorpg.engine.analysis.reach import confirm
from nanorpg.engine.analysis.regions import (
    RegionStatics,
    declared_regions,
    region_statics,
)
from nanorpg.engine.analysis.walk import DEFAULT_MAX_STATES
from nanorpg.engine.extensions import build_addons
from nanorpg.engine.models import Condition, ContentError, InitialState, Scene, Story
from nanorpg.engine.prose import presented, scene_text, term_values
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.state import (
    GameState,
    available_choices,
    choice_key,
    commit_choice,
    counted,
    evaluate,
    start_state,
)
from nanorpg_mcp import stories
from nanorpg_mcp.reading import choice_line, preview, unknown_region, unknown_scene
from nanorpg_mcp.results import ArgumentError, Result, StoryProblems
from nanorpg_mcp.witnesses import routes_in, witness_paths

__all__ = [
    "ARRIVALS_SHOWN",
    "FULL_STEPS",
    "MAX_STEPS",
    "NOT_A_WITNESS",
    "TRACE_STEPS",
    "Opening",
    "brief_trace",
    "play",
    "route_source",
    "route_to",
    "trace",
    "unmet",
    "witnessed_arrivals",
]

#: Longest route accepted. Far past any real route; bounds a runaway call.
MAX_STEPS: Final = 1000


#: How many of a route's last steps are shown in full; earlier ones are one
#: line each, so a long route's answer stays small.
FULL_STEPS: Final = 25

#: How many of a found route's last steps its trace names.
TRACE_STEPS: Final = 12


def _changes(before: Result, after: Result) -> Result:
    """What one step changed, from two :func:`_state` snapshots."""
    changed: Result = {}
    flags = {
        **{f: True for f in after.get("flags", []) if f not in before.get("flags", [])},
        **{
            f: False for f in before.get("flags", []) if f not in after.get("flags", [])
        },
    }
    items = {
        **{
            i: "added"
            for i in after.get("items", [])
            if i not in before.get("items", [])
        },
        **{
            i: "removed"
            for i in before.get("items", [])
            if i not in after.get("items", [])
        },
    }
    old_vars, new_vars = before.get("vars", {}), after.get("vars", {})
    values = {n: v for n, v in new_vars.items() if old_vars.get(n, 0) != v}
    for name, shown in (("flags", flags), ("items", items), ("vars", values)):
        if shown:
            changed[name] = dict(sorted(shown.items()))
    return changed


def _state(state: GameState) -> Result:
    """The player's state, with empty parts left out."""
    shown: Result = {}
    if state.flags:
        shown["flags"] = sorted(state.flags)
    if state.inventory:
        shown["items"] = list(state.inventory)
    if state.vars:
        shown["vars"] = dict(sorted(state.vars.items()))
    return shown


def unmet(scene: Scene, index: int, state: GameState) -> list[str]:
    """Why choice ``index`` of ``scene`` is not on offer in ``state``.

    Each failing requirement as a phrase, so an author sees which part of a
    gate is shut -- not just that it is. A failing ``when`` is told apart from
    a failing ``if``, since only the latter can be teased with ``locked``.
    """
    choice = scene.choices[index]
    reasons: list[str] = []
    if choice.once and choice_key(scene.id, index) in state.consumed:
        reasons.append("it is a once choice already taken")
    if choice.when is not None:
        reasons.extend(f"when: {why}" for why in _failing(choice.when, state))
    if choice.condition is not None:
        reasons.extend(_failing(choice.condition, state))
    return reasons


def _failing(condition: Condition, state: GameState) -> list[str]:
    """Each part of ``condition`` that fails in ``state``, as a phrase."""
    reasons: list[str] = []
    missing = [f for f in condition.all_flags if f not in state.flags]
    if missing:
        reasons.append(f"needs flag(s) {', '.join(missing)}")
    if condition.any_flags and not any(f in state.flags for f in condition.any_flags):
        reasons.append(f"needs one of flag(s) {', '.join(condition.any_flags)}")
    blocking = [f for f in condition.none_flags if f in state.flags]
    if blocking:
        reasons.append(f"flag(s) {', '.join(blocking)} must not be set")
    lacking = [i for i in condition.items if i not in state.inventory]
    if lacking:
        reasons.append(f"needs item(s) {', '.join(lacking)}")
    if condition.count is not None and not evaluate(
        Condition(count=condition.count), state
    ):
        names = ", ".join((*condition.count.flags, *condition.count.items))
        wanted = " and ".join(f"{op} {value:g}" for op, value in condition.count.ops)
        reasons.append(
            f"needs a count of [{names}] {wanted} "
            f"(it is {counted(condition.count, state)})"
        )
    for check in condition.var_checks:
        if not evaluate(Condition(var_checks=(check,)), state):
            value = state.vars.get(check.name, 0)
            reasons.append(
                f"needs {check.name} {check.op} {check.value:g} (it is {value:g})"
            )
    return reasons


def _screen(story: Story, state: GameState) -> str:
    """The screen the player is looking at, exactly as the loop draws it."""
    scene = presented(story.scenes[state.scene], state, story.terms)
    addons = build_addons(story.addons)
    buffer = io.StringIO()
    Renderer(buffer, color=False, clear=False).render_scene(
        story.title,
        scene,
        story.art.get(scene.art) if scene.art is not None else None,
        available_choices(scene, state),
        locked=[note for addon in addons for note in addon.choice_notes(scene, state)],
        header_lines=[line for addon in addons for line in addon.header_lines(state)],
    )
    return buffer.getvalue().rstrip("\n")


def _with_paragraphs(entry: Result, scene: Scene, state: GameState) -> Result:
    """``entry`` plus which of ``scene``'s paragraphs show in ``state``.

    Only for a scene that has paragraphs: the indices of those whose condition
    holds, so an author can see a reaction fire without reading the prose.
    """
    if scene.paragraphs:
        entry["paragraphs_shown"] = [
            index
            for index, paragraph in enumerate(scene.paragraphs)
            if evaluate(paragraph.condition, state)
        ]
    return entry


def trace(story: Story, picks: Sequence[int]) -> list[str]:
    """Each step of a route the walk found, as ``scene#choice``.

    A route of bare indices makes a reader replay it in their head; naming the
    scene of every step makes it readable at a glance.
    """
    state = start_state(story)
    steps: list[str] = []
    for pick in picks:
        scene = story.scenes[state.scene]
        steps.append(f"{scene.id}#{pick}")
        commit_choice(scene, pick, state)
        state.scene = scene.choices[pick].goto
    return steps


def brief_trace(story: Story, picks: Sequence[int]) -> list[str]:
    """The last :data:`TRACE_STEPS` steps of a route as ``scene#choice``,
    after a count of the earlier ones: how a long route arrives, readably."""
    steps = trace(story, picks)
    if len(steps) <= TRACE_STEPS:
        return steps
    earlier = len(steps) - TRACE_STEPS
    return [f"... {earlier} earlier step(s)", *steps[earlier:]]


def route_source(
    route: Sequence[int], witnesses: Sequence[tuple[str, Sequence[int]]]
) -> str:
    """Where a found route came from: the witness it starts, or the search."""
    for label, recorded in witnesses:
        if tuple(recorded[: len(route)]) == tuple(route):
            return f"witness '{label}'"
    return "search"


def witnessed_arrivals(
    story: Story,
    statics: RegionStatics,
    witnesses: Sequence[tuple[str, Sequence[int]]],
) -> dict[int, list[tuple[str, list[int]]]]:
    """Which of a region's arrival states the ``witnesses`` enter it in.

    Each is replayed (as far as the game takes it); every step into the
    region's entry from outside it is an arrival, numbered as
    :meth:`~RegionStatics.arrivals` numbers them. Maps each arrival reached
    to the ``(label, route to the entry)`` of every witness arriving so.
    """
    found: dict[int, list[tuple[str, list[int]]]] = {}
    for label, route in witnesses:
        state = start_state(story)
        for step, pick in enumerate(route):
            scene = story.scenes[state.scene]
            if pick not in {index for index, _c in available_choices(scene, state)}:
                break
            commit_choice(scene, pick, state)
            state.scene = scene.choices[pick].goto
            if state.scene == statics.entry and scene.id not in statics.inside:
                number = statics.arrival_of(story, state)
                if number is not None:
                    found.setdefault(number, []).append(
                        (label, list(route[: step + 1]))
                    )
    return found


def route_to(story: Story, root: Path, scene_id: str) -> tuple[list[int], str]:
    """A replayed route from the start to ``scene_id`` and where it came from
    (:func:`route_source`), or why there is none.

    The story's own witnesses are tried first, then the reachability search
    (bounded, so it always answers).
    """
    if scene_id not in story.scenes:
        raise unknown_scene(scene_id, list(story.scenes))
    witnesses = routes_in(witness_paths(root, None))
    reach = confirm(
        story,
        witnesses=witnesses,
        only={scene_id},
        budget=DEFAULT_MAX_STATES,
    )
    route = reach.routes.get(scene_id)
    if route is not None:
        return list(route), route_source(route, witnesses)
    if scene_id in reach.dead:
        why = "it can never be reached: no state of play leads there"
    elif scene_id in reach.unconfirmed:
        why = f"none was found ({reach.unconfirmed[scene_id]})"
    else:
        # Not even linked: no chain of choices from the start leads there.
        why = "no choice of any scene the start leads to links to it"
    raise ArgumentError(
        f"no route to scene '{scene_id}': {why}",
        [
            "Play towards it yourself: play_path with to=<a scene before it> "
            "(read_scene's linked_from names them), then add choices."
        ],
    )


@dataclass(frozen=True)
class Opening:
    """Where a play starts when it is not the story's start.

    Either ``scene`` in ``state`` (flags, items, vars as ``meta.json``'s
    ``initial`` writes them; anything unnamed is unset), or ``region``'s
    arrival state number ``arrival``.
    """

    scene: str | None = None
    state: dict[str, Any] | None = None
    region: str | None = None
    arrival: int | None = None


#: How many of a region's arrival states a from_region answer describes.
ARRIVALS_SHOWN: Final = 16

#: Region problems that leave its arrival states unlisted.
_UNLISTED: Final = frozenset({"region-too-wide", "region-var-unbounded"})

#: How an arrival that sets nothing the region reads is described.
_NOTHING_READ: Final = "nothing the region reads is set"

#: What a play from a chosen state answers instead of a witness route.
NOT_A_WITNESS: Final = (
    "This play did not start at the story's start, so its choices are not a "
    "route: save_witness cannot use them, and the state it started in may not "
    "be one real play can arrive in."
)


def _opened(
    story: Story,
    opening: Opening,
    to: str | None,
    witnesses: Sequence[tuple[str, Sequence[int]]] = (),
) -> tuple[Story, GameState, Result]:
    """The story to play mid-draft, the state play starts in, and what to say.

    Scenes linked but unwritten stand in as endings, so another author's
    unfinished part never stops this one being read.
    """
    if to is not None:
        raise ArgumentError(
            "to plays from the story's start; from_scene and from_region "
            "start elsewhere -- pass one or the other",
            ["Drop to, and pass choices to take from the opening scene."],
        )
    if (opening.scene is None) == (opening.region is None):
        raise ArgumentError(
            "pass from_scene or from_region, not both",
            [
                "from_scene with state starts in a scene in a state you choose; "
                "from_region with arrival starts at a region's entry in one of "
                "its arrival states."
            ],
        )
    if opening.region is None and opening.arrival is not None:
        raise ArgumentError(
            "arrival picks one of a region's arrival states: it needs from_region",
            ["Pass from_region=<the region's entry scene id> with arrival."],
        )
    if opening.scene is None and opening.state is not None:
        raise ArgumentError(
            "state goes with from_scene; a from_region play starts in the "
            "arrival state you pick with arrival",
            ["Drop state, or play from_scene=<the region's entry> with it."],
        )
    story, unwritten = stories.drafted(story)
    fatal = stories.graph_problems(story)
    if fatal:
        raise StoryProblems(fatal)
    if opening.region is not None:
        state, about = _arrival(story, opening.region, opening.arrival or 0, witnesses)
    else:
        assert opening.scene is not None
        state, about = _chosen(story, opening.scene, opening.state or {})
    if unwritten:
        about["unwritten_scenes_as_endings"] = len(unwritten)
    return story, state, about


def _chosen(story: Story, scene: str, raw: dict[str, Any]) -> tuple[GameState, Result]:
    """Scene ``scene`` in the state ``raw`` names (nothing else set)."""
    if scene not in story.scenes:
        raise unknown_scene(scene, list(story.scenes))
    try:
        initial = InitialState.from_dict(raw, "state")
    except ContentError as err:
        raise ArgumentError(
            str(err),
            [
                'Pass state as {"flags": [names], "items": [names], "vars": '
                '{"name": number}}; leave out what is unset.'
            ],
        ) from err
    state = GameState(
        scene=scene,
        flags=set(initial.flags),
        inventory=list(initial.items),
        vars=dict(initial.vars),
    )
    return state, {"scene": scene, "state": _state(state)}


def _arrival(
    story: Story,
    region: str,
    index: int,
    witnesses: Sequence[tuple[str, Sequence[int]]] = (),
) -> tuple[GameState, Result]:
    """Region ``region``'s arrival state number ``index``, and the first few."""
    declared = declared_regions(story)
    if region not in declared:
        raise unknown_region(region, sorted(declared))
    [statics] = region_statics(replace(story, check="regions"), [region])
    unlisted = [f for f in statics.findings if f.code in _UNLISTED]
    if unlisted:
        raise ArgumentError(
            f"region '{region}' has no list of arrival states to start from: "
            f"{unlisted[0].message}",
            [
                f"Play it with from_scene='{region}' and a state you choose, or "
                f"fix the region first (check_story with region='{region}')."
            ],
        )
    if statics.starts == 0:
        raise ArgumentError(
            f"nothing can arrive at region '{region}': no choice outside it "
            "leads in, and it is not the start",
            [f"Play it with from_scene='{region}' and a state you choose."],
        )
    if index >= statics.starts:
        raise ArgumentError(
            f"region '{region}' has {statics.starts} arrival state(s): pass "
            f"arrival from 0 to {statics.starts - 1}",
            [
                "Call play_path with from_region alone to list the first "
                f"{ARRIVALS_SHOWN}."
            ],
        )
    keys = statics.live.bits
    listed = list(
        itertools.islice(statics.arrivals(story), max(index + 1, ARRIVALS_SHOWN))
    )
    chosen = listed[index]
    state = GameState(
        scene=region,
        flags={name for kind, name in chosen.bits if kind == FLAG},
        inventory=sorted(name for kind, name in chosen.bits if kind == ITEM),
        vars=statics.played_values(story, chosen),
        consumed={name for kind, name in chosen.bits if kind == ONCE},
    )
    about: Result = {
        "region": region,
        "arrival": index,
        "arrival_states": statics.starts,
        "when": chosen.describe(keys) or _NOTHING_READ,
        "state": _state(state),
        "arrivals": [
            f"{number}: {arrival.describe(keys) or _NOTHING_READ}"
            for number, arrival in enumerate(listed[:ARRIVALS_SHOWN])
        ],
    }
    if statics.starts > ARRIVALS_SHOWN:
        about["arrivals_not_listed"] = (
            f"{statics.starts - ARRIVALS_SHOWN} more, numbered {ARRIVALS_SHOWN} "
            f"to {statics.starts - 1}: pass arrival=N to start in one and see it"
        )
    if state.consumed:
        about["once_taken"] = sorted(state.consumed)
    arriving = witnessed_arrivals(story, statics, witnesses).get(index)
    if arriving:
        label, way_in = arriving[0]
        about["witness"] = {
            "label": label,
            "route_to_entry": way_in,
            "note": (
                f"saved witness '{label}' enters the region in this arrival "
                "state: play_path with choices=route_to_entry (from the "
                "start) followed by your choices is a real route, which "
                "save_witness takes"
            ),
        }
    else:
        about["witness"] = (
            "no saved witness enters the region in this arrival state, so a "
            "real route to it is still to be found (generate_witnesses, or "
            "play_path towards the entry)"
        )
    if statics.proof_void:
        about["note"] = (
            f"region '{region}' has errors (check_story with region='{region}' "
            "lists them), so its arrival states may be incomplete"
        )
    return state, about


def play(
    root: Path,
    picks: Sequence[int],
    overlays: Sequence[Path],
    to: str | None = None,
    opening: Opening | None = None,
) -> Result:
    """Walk ``picks`` from the start; report each step and where play stands.

    With ``to``, a route to that scene is found first and ``picks`` continue
    from there. With ``opening``, play starts where it says instead.
    """
    found: list[int] | None = None
    source = ""
    about: Result | None = None
    if opening is not None:
        story, state, about = _opened(
            stories.compose(root, overlays),
            opening,
            to,
            routes_in(witness_paths(root, None)),
        )
    else:
        story = stories.load(root, overlays)
        if to is not None:
            found, source = route_to(story, root, to)
            picks = [*found, *picks]
        state = start_state(story)
    steps: list[Result] = []
    stopped: str | None = None
    for number, pick in enumerate(picks, 1):
        scene = story.scenes[state.scene]
        offered = available_choices(scene, state)
        if not offered:
            left = len(picks) - number + 1
            stopped = (
                f"scene '{scene.id}' is an ending, so the last {left} choice(s) "
                "were not used"
            )
            break
        if pick not in {index for index, _choice in offered}:
            stopped = f"step {number}: choice {pick} is not on offer in scene "
            stopped += f"'{scene.id}'"
            if 0 <= pick < len(scene.choices):
                stopped += " -- " + "; ".join(unmet(scene, pick, state))
            else:
                stopped += f" (it has choices 0-{len(scene.choices) - 1})"
            break
        # The label as the player reads it, terms filled in.
        choice = presented(scene, state, story.terms).choices[pick]
        on_offer = [index for index, _choice in offered]
        step = _with_paragraphs(
            {
                "step": number,
                "scene": scene.id,
                "text": preview(scene_text(scene, state, story.terms)),
            },
            scene,
            state,
        )
        before = _state(state)
        commit_choice(scene, pick, state)
        state.scene = choice.goto
        step.update(
            offered=on_offer,
            chose=choice_line(pick, choice),
            changed=_changes(before, _state(state)),
        )
        steps.append(step)

    scene = presented(story.scenes[state.scene], state, story.terms)
    offered = available_choices(scene, state)
    hidden = [
        f"{index}: {choice.label!r} -- " + "; ".join(unmet(scene, index, state))
        for index, choice in enumerate(scene.choices)
        if index not in {i for i, _c in offered}
    ]
    now: Result = {
        "scene": scene.id,
        **_with_paragraphs({}, story.scenes[scene.id], state),
        "ending": not offered,
        "offered": [choice_line(index, choice) for index, choice in offered],
        "not_offered": hidden,
        "state": _state(state),
        "screen": _screen(story, state),
    }
    if story.terms:
        now["terms"] = term_values(story.terms, state)
    taken = list(picks[: len(steps)])
    cut = max(0, len(steps) - FULL_STEPS)
    answer: Result = {"ok": True, "path": str(root)}
    if about is not None:
        answer["opening"] = about
        answer["not_a_witness"] = NOT_A_WITNESS
    if found is not None:
        # The way there is route_to; the steps shown start at the scene.
        answer["route_to"] = found
        answer["route_to_from"] = source
        answer["route_to_through"] = brief_trace(story, found)
        cut = min(len(found), len(steps))
        taken = taken[cut:]
        if cut == len(steps) and stopped is None:
            answer["note"] = (
                f"steps is empty because no choices followed to='{to}': the "
                f"{len(found)} steps of route_to were played to get here "
                "(route_to_through names the last of them)"
            )
    elif cut:
        # A long route: the early steps as one line each, the rest in full.
        answer["earlier_steps"] = [
            f"{step['step']}: {step['scene']}#{step['chose']}" for step in steps[:cut]
        ]
    return {
        **answer,
        "steps": steps[cut:],
        "now": now,
        "stopped": stopped,
        "next_steps": _next_steps(
            scene.id, bool(offered), stopped, taken, _again(to, opening)
        ),
    }


def _again(to: str | None, opening: Opening | None) -> str:
    """The arguments that replay this play's opening, for a next step."""
    if opening is not None and opening.region is not None:
        return f"from_region='{opening.region}', arrival={opening.arrival or 0} and "
    if opening is not None:
        return f"from_scene='{opening.scene}', the same state and "
    return f"to='{to}' and " if to is not None else ""


def _next_steps(
    scene_id: str,
    has_choices: bool,
    stopped: str | None,
    taken: list[int],
    again: str = "",
) -> list[str]:
    """Where to go from the scene play stopped in."""
    steps: list[str] = []
    if stopped is not None:
        steps.append(
            "The route stopped early (see stopped): the steps before it were "
            "played, the rest were not -- ok is true only because the call "
            "itself worked. Pick a choice index from now.offered instead."
        )
    if has_choices:
        steps.append(
            f"To continue, call play_path with {again}choices="
            f"[{''.join(f'{pick}, ' for pick in taken)}N] where N is an index "
            "from now.offered."
        )
    else:
        steps.append(
            f"This is the ending '{scene_id}'. check_story with depth='full' "
            "lists a route to every ending."
        )
    return steps
