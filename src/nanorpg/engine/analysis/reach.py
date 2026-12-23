"""Witness reachability: what play can reach, proved without a whole walk.

Every statically reachable scene, every choice of one, and every ending gets
one of three verdicts, each justified only by a proof:

- **reachable** -- a route from the start, replayed through the real engine
  (:func:`~nanorpg.engine.state.start_state`, ``available_choices``,
  ``commit_choice``), arrives at it. Everything a successful replay passes --
  each scene visited and each choice offered along the way -- is confirmed
  with it.
- **dead** -- a *completed* over-approximation never reaches it: a walk of a
  slice (:mod:`.slice`), or a region walk (passed in by the caller).
- **unconfirmed** -- neither, within the budget; reported by name, never as
  dead and never dropped.

The search for one target (section 6.3 of the design): walk the slice that
tracks only the keys ``K`` its own condition reads; if the target does not
occur, it is dead; otherwise replay the slice's shortest route to it. A route
the real engine blocks is blocked by a choice whose condition reads a key
outside ``K`` (inside ``K`` the slice and the engine agree step for step), so
``K`` gains that choice's keys and the search goes round again. Walks are
cached by ``K``: targets in one part of a story converge on the same few key
sets. Author recordings passed as witnesses are replayed first.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from nanorpg.engine.analysis.domains import FLAG, ITEM, ONCE, Key
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.analysis.slice import VAR, Slicer, choice_reads
from nanorpg.engine.analysis.walk import (
    DEFAULT_MAX_STATES,
    WalkResult,
    compile_plan,
    run_plan,
)
from nanorpg.engine.models import Choice, Scene, Story
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
    start_state,
)
from nanorpg.engine.validator import reachable_scenes

__all__ = ["WITNESS_ROUNDS", "Reach", "Replay", "confirm", "reach_findings", "replay"]

#: How many times one target's key set may grow before it is left unconfirmed.
WITNESS_ROUNDS = 12

#: The most keys a scene's ways in may read to seed its first search.
_FIRST_KEYS = 4

#: How many moves further back a checkpoint search looks once it has met one.
_SLACK = 2

#: A walk from a checkpoint is tried only over at most 1/_LOCAL of the story.
_LOCAL = 4

#: The most checkpoints kept per scene (distinct states, first come).
_CHECKPOINTS = 4

#: A target: a scene id, or a ``(scene id, choice index)`` pair.
Target = str | tuple[str, int]


@dataclass(frozen=True)
class Replay:
    """One route played through the real engine.

    ``visited`` are the scenes it stood in, ``offered`` every choice offered
    in them, ``scene`` where it stands at the end. ``blocked`` is the step
    (0-based), scene and choice index of the first move the engine refused,
    or ``None`` when every move was taken. ``firsts`` maps each visited scene
    to the step it was first stood in (so ``route[:step]`` reaches it).
    """

    visited: frozenset[str]
    offered: frozenset[tuple[str, int]]
    scene: str
    blocked: tuple[int, str, int] | None = None
    ended: bool = False
    firsts: Mapping[str, int] = field(default_factory=dict)


def replay(
    story: Story,
    route: Sequence[int],
    on_stand: Callable[[int, GameState], None] | None = None,
) -> Replay:
    """Play ``route`` (authored choice indices from the start) in the real engine.

    ``ended`` is true when every move was taken and the scene reached offers
    nothing and has no choices: an ending. ``on_stand``, if given, is called
    with the step and the state at every scene the replay stands in.
    """
    state = start_state(story)
    visited: set[str] = set()
    offered: set[tuple[str, int]] = set()
    firsts: dict[str, int] = {}

    def stand(step: int) -> tuple[Scene, list[int]]:
        if on_stand is not None:
            on_stand(step, state)
        scene = story.scenes[state.scene]
        visited.add(scene.id)
        firsts.setdefault(scene.id, step)
        available = [i for i, _choice in available_choices(scene, state)]
        offered.update((scene.id, i) for i in available)
        return scene, available

    for step, index in enumerate(route):
        scene, available = stand(step)
        if index not in available:
            blocked = (step, scene.id, index)
            return Replay(
                frozenset(visited), frozenset(offered), scene.id, blocked, firsts=firsts
            )
        commit_choice(scene, index, state)
        state.scene = scene.choices[index].goto
    scene, _available = stand(len(route))
    return Replay(
        frozenset(visited),
        frozenset(offered),
        scene.id,
        ended=not scene.choices,
        firsts=firsts,
    )


@dataclass
class Reach:
    """Every verdict of one :func:`confirm` run.

    ``scenes`` and ``choices`` are confirmed reachable; ``endings`` maps each
    confirmed ending to a replayed route reaching it. ``dead`` maps a target
    to the keys of the slice that proved it dead (``None``: proved by the
    caller, e.g. a region). ``unconfirmed`` maps a target to why not.
    ``broken`` lists witnesses the engine refused, with the refusal;
    ``astray`` those that replay whole but end at another scene than the one
    their label names, with where they end.
    ``routes`` maps each confirmed scene to the shortest replayed route found
    that stands in it; ``taken`` each broken witness to the part of its route
    the engine took before refusing it.
    ``scope`` is the scenes a narrowed run gave verdicts to (``None``: all);
    ``exhausted`` is true when the search's total budget ran out; ``work``
    is what that budget counts: the states walked, plus one per scene for
    each slice compiled (on a large story, compiling a slice costs more than
    walking it).
    """

    scenes: set[str] = field(default_factory=set)
    choices: set[tuple[str, int]] = field(default_factory=set)
    endings: dict[str, tuple[int, ...]] = field(default_factory=dict)
    dead: dict[Target, frozenset[Key] | None] = field(default_factory=dict)
    unconfirmed: dict[Target, str] = field(default_factory=dict)
    broken: list[tuple[str, tuple[int, str, int]]] = field(default_factory=list)
    astray: list[tuple[str, str]] = field(default_factory=list)
    states: int = 0
    truncated: bool = False
    linked: frozenset[str] = frozenset()
    pairs: frozenset[tuple[str, int]] = frozenset()
    scope: frozenset[str] | None = None
    exhausted: bool = False
    work: int = 0
    routes: dict[str, tuple[int, ...]] = field(default_factory=dict)
    taken: dict[str, tuple[int, ...]] = field(default_factory=dict)


class _Search:
    """The shared state of one :func:`confirm` run: the story, walks, verdicts."""

    def __init__(
        self, story: Story, max_states: int, reach: Reach, budget: int | None = None
    ) -> None:
        self.story = story
        self.max_states = max_states
        self.budget = budget
        self.reach = reach
        self.walks: dict[frozenset[Key], WalkResult] = {}
        self.slicer = Slicer(story)
        self.targets: list[Target] = []
        self.into: dict[str, list[tuple[str, int, Choice]]] = {}
        for sid, scene in story.scenes.items():
            for i, choice in enumerate(scene.choices):
                self.into.setdefault(choice.goto, []).append((sid, i, choice))
        self.depth = _depths(story)
        #: States replays stood in, a few per scene, with the route there (6.5).
        self.checkpoints: dict[str, list[_Origin]] = {}

    def play(self, route: Sequence[int]) -> Replay:
        """Replay ``route``, crediting it and keeping checkpoints along it."""
        route = tuple(route)

        def keep(step: int, state: GameState) -> None:
            kept = self.checkpoints.setdefault(state.scene, [])
            if len(kept) < _CHECKPOINTS and all(o.state != state for o in kept):
                kept.append(_Origin(state.scene, route[:step], _copy(state)))

        played = replay(self.story, route, keep)
        self.credit(played, route)
        return played

    def between(self, origin: str, scene: str) -> frozenset[str]:
        """Every scene on some way from ``origin`` to ``scene`` (both included).

        The scenes leading to ``scene`` are walked back from it; those of
        them ``origin`` leads to are the corridor a route between the two
        never leaves.
        """
        back = {scene}
        stack = [scene]
        while stack:
            for sid, _i, _choice in self.into.get(stack.pop(), []):
                if sid not in back:
                    back.add(sid)
                    stack.append(sid)
        found = {origin}
        stack = [origin]
        while stack:
            for choice in self.story.scenes[stack.pop()].choices:
                if choice.goto in back and choice.goto not in found:
                    found.add(choice.goto)
                    stack.append(choice.goto)
        return frozenset(found)

    def nearby(self, scene: str) -> list[_Origin]:
        """Checkpoints near ``scene`` to search from, nearest scene first.

        Searching backward from ``scene``, the first checkpoints met are the
        nearest; :data:`_SLACK` steps further usually reaches the hub they
        hang off, which gives a route room to gather what it needs. Those of
        the shallowest scene met are returned (none at the start: that is the
        global search's).
        """
        found: list[_Origin] = []
        frontier, seen, extra = [scene], {scene}, 0
        while frontier and extra <= _SLACK:
            ahead: list[str] = []
            for here in frontier:
                found += self.checkpoints.get(here, [])
                for sid, _i, _choice in self.into.get(here, []):
                    if sid not in seen:
                        seen.add(sid)
                        ahead.append(sid)
            if found:
                extra += 1
            frontier = sorted(ahead)
        found = [o for o in found if o.scene != self.story.start]
        if not found:
            return []
        shallowest = min(self.depth[o.scene] for o in found)
        return [o for o in found if self.depth[o.scene] == shallowest]

    def local(self, keys: frozenset[Key], target: Target) -> tuple[int, ...] | None:
        """A route to ``target`` through the slice tracking ``keys``, walked from
        a checkpoint near it over the scenes between the two only (6.5) -- a
        walk local to the target, however long the story before it. ``None``
        if none is found that way; it proves nothing either way."""
        scene_of = target if isinstance(target, str) else target[0]
        for origin in self.nearby(scene_of):
            corridor = self.between(origin.scene, scene_of)
            if len(corridor) * _LOCAL > len(self.story.scenes):
                # Most of the story: the global walk, cached, costs no more.
                continue
            plan = compile_plan(
                self.slicer.slice(keys, within=corridor, start=origin.scene)
            )
            start = plan.encode(
                origin.scene,
                flags=[f for f in origin.state.flags if (FLAG, f) in keys],
                items=[i for i in origin.state.inventory if (ITEM, i) in keys],
                vars={n: v for n, v in origin.state.vars.items() if (VAR, n) in keys},
                consumed=[c for c in origin.state.consumed if (ONCE, c) in keys],
            )
            walk = run_plan(
                plan,
                [start],
                max_states=self.cap(len(corridor)),
                trace=True,
                until=target,
            )
            self.reach.states += walk.states_explored
            self.reach.work += walk.states_explored + len(corridor)
            found = _occurs(walk, target)
            if found is not None:
                assert walk.trail is not None
                return origin.route + walk.trail.route(found)
        return None

    def cap(self, compiling: int) -> int:
        """The most states the next walk may take: ``max_states``, and never
        past the search's total budget (counting ``compiling`` scenes)."""
        if self.budget is None:
            return self.max_states
        left = self.budget - self.reach.work - compiling
        return max(1, min(self.max_states, left))

    def walk(self, keys: frozenset[Key], target: Target) -> WalkResult:
        """The slice walk tracking ``keys``, far enough to find ``target``.

        The first walk with a key set stops as soon as it finds its target;
        a later target with the same keys reuses it if it found that one too,
        and otherwise walks again to the end -- so no key set is walked more
        than twice.
        """
        found = self.walks.get(keys)
        if found is None or (found.stopped and _occurs(found, target) is None):
            plan = compile_plan(self.slicer.slice(keys))
            # Never past the search's total: a walk the budget cuts short is
            # truncated, so its targets are unconfirmed, never dead.
            found = run_plan(
                plan,
                [plan.start],
                max_states=self.cap(len(self.story.scenes)),
                trace=True,
                until=target if found is None else None,
            )
            self.walks[keys] = found
            self.reach.states += found.states_explored
            self.reach.work += found.states_explored + len(self.story.scenes)
            self.reach.truncated = self.reach.truncated or found.truncated
            if not found.stopped and not found.truncated:
                self.bury(found, keys)
        return found

    def bury(self, walk: WalkResult, keys: frozenset[Key]) -> None:
        """Every target a completed slice walk never reaches is dead: say so."""
        assert walk.trail is not None
        for target in self.targets:
            if _occurs(walk, target) is None and not self.settled(target):
                self.reach.dead[target] = keys
                self.reach.unconfirmed.pop(target, None)

    def credit(self, played: Replay, route: Sequence[int]) -> None:
        """Confirm everything a replay passed, and an ending it arrived at."""
        self.reach.scenes |= played.visited
        self.reach.choices |= played.offered
        for scene_id, step in played.firsts.items():
            known = self.reach.routes.get(scene_id)
            if known is None or step < len(known):
                self.reach.routes[scene_id] = tuple(route[:step])
        if played.ended:
            known = self.reach.endings.get(played.scene)
            if known is None or len(route) < len(known):
                self.reach.endings[played.scene] = tuple(route)

    def settled(self, target: Target) -> bool:
        reach = self.reach
        if isinstance(target, str):
            return target in reach.scenes or target in reach.dead
        return target in reach.choices or target in reach.dead

    def search(self, target: Target) -> None:
        """Confirm ``target``, prove it dead, or say why neither."""
        if isinstance(target, str):
            # What gates the ways in is what usually blocks a route there --
            # when that is a few keys; a hub many gated scenes return to
            # starts from nothing instead.
            keys: frozenset[Key] = frozenset(
                key
                for sid, index, choice in self.into.get(target, [])
                for key in choice_reads(sid, index, choice)
                if key[0] != ONCE
            )
            if len(keys) > _FIRST_KEYS:
                keys = frozenset()
        else:
            scene_id, index = target
            choice = self.story.scenes[scene_id].choices[index]
            keys = frozenset(choice_reads(scene_id, index, choice))
        why = "no route replayed"
        for _round in range(WITNESS_ROUNDS):
            route = self.local(keys, target)
            if route is None:
                walk = self.walk(keys, target)
                found = _occurs(walk, target)
                if found is None:
                    if walk.truncated:
                        self.reach.unconfirmed[target] = (
                            f"the search tracking {_keys(keys)} ran out of budget"
                        )
                    else:
                        self.reach.dead[target] = keys
                    return
                assert walk.trail is not None
                route = walk.trail.route(found)
            played = self.play(route)
            if self.settled(target):
                return
            # A traced route leads to a state at the target (offering the
            # choice), so a full replay settles it; only a refusal gets here.
            assert played.blocked is not None
            step, scene_id, index = played.blocked
            choice = self.story.scenes[scene_id].choices[index]
            more = keys | choice_reads(scene_id, index, choice)
            why = (
                f"a route tracking {_keys(keys)} needs {scene_id!r} choice {index} "
                f"at step {step}, which play did not offer"
            )
            # `more` always grows (inside the keys tracked, the slice and the
            # engine agree); were it not to, the rounds still run out.
            keys = more
        self.reach.unconfirmed[target] = why


@dataclass(frozen=True)
class _Origin:
    """A checkpoint: a state a replay stood in, and the route that got there."""

    scene: str
    route: tuple[int, ...]
    state: GameState


def _copy(state: GameState) -> GameState:
    return GameState(
        state.scene,
        set(state.flags),
        list(state.inventory),
        dict(state.vars),
        set(state.consumed),
    )


def _occurs(walk: WalkResult, target: Target) -> int | None:
    """The first state of ``walk`` at ``target`` (offering it), if any."""
    assert walk.trail is not None
    if isinstance(target, str):
        return walk.trail.scenes.get(target)
    return walk.trail.offers.get(target)


def _keys(keys: Iterable[Key]) -> str:
    names = sorted(f"{kind} {name}" for kind, name in keys)
    if not names:
        return "no state at all"
    if len(names) > 6:
        return f"{len(names)} keys ({', '.join(names[:6])}, ...)"
    return f"{len(names)} key{'s' if len(names) > 1 else ''} ({', '.join(names)})"


def confirm(
    story: Story,
    *,
    max_states: int = DEFAULT_MAX_STATES,
    witnesses: Iterable[tuple[str, Sequence[int]]] = (),
    dead: Iterable[Target] = (),
    only: Collection[str] | None = None,
    budget: int | None = None,
) -> Reach:
    """Give every scene, choice and ending of ``story`` a verdict.

    ``witnesses`` are ``(label, route)`` pairs replayed first; ``dead`` are
    targets already proved dead by the caller (region walks). Each slice walk
    is bounded by ``max_states``. ``only`` narrows the verdicts to those
    scenes and their choices. ``budget`` bounds the work of every slice walk
    together (:attr:`Reach.work`): each walk stops where the total would pass
    it, and once it is spent each target not yet settled is left unconfirmed,
    saying so, so the search always answers. Assumes the graph validates.
    """
    reach = Reach()
    search = _Search(story, max_states, reach, budget)
    for target in dead:
        reach.dead[target] = None
    for label, route in witnesses:
        played = search.play(route)
        if played.blocked is not None:
            reach.broken.append((label, played.blocked))
            reach.taken[label] = tuple(route[: played.blocked[0]])
        elif label in story.scenes and played.scene != label:
            # A label naming a scene is a claim that the route ends there.
            reach.astray.append((label, played.scene))
    linked = reachable_scenes(story)
    if only is not None:
        linked &= set(only)
        reach.scope = frozenset(only)
    reach.linked = frozenset(linked)
    depth = _depths(story)
    endings = sorted((s for s in linked if not story.scenes[s].choices), key=str)
    scenes = sorted(linked, key=lambda s: (-depth[s], s))
    choices = [
        (s, i) for s in sorted(linked) for i in range(len(story.scenes[s].choices))
    ]
    targets: list[Target] = [*endings, *scenes, *choices]
    reach.pairs = frozenset(choices)
    search.targets = targets
    for target in targets:
        if search.settled(target) or target in reach.unconfirmed:
            continue
        if budget is not None and reach.work >= budget:
            reach.exhausted = reach.truncated = True
            reach.unconfirmed[target] = (
                f"the search's budget of {budget} states was spent before it was tried"
            )
            continue
        search.search(target)
    return reach


def reach_findings(story: Story, reach: Reach) -> list[Finding]:
    """The findings of a :func:`confirm` run, for the report.

    Proved-dead targets reuse ``ghost-scene`` and ``dead-choice`` with the
    proof named (targets the caller proved dead are its to report); a choice
    is reported only in a scene confirmed reachable, as the whole walk does.
    """
    findings: list[Finding] = []
    for label, (step, scene_id, index) in reach.broken:
        findings.append(
            Finding(
                Severity.WARNING,
                f"witness {label!r} is refused at step {step}: {scene_id!r} choice "
                f"{index} is not offered there. Re-record it, or fix the route.",
                code="witness-broken",
                scene=scene_id,
                choice=index,
                route=reach.taken.get(label, ()),
            )
        )
    for label, scene_id in reach.astray:
        findings.append(
            Finding(
                Severity.WARNING,
                f"witness {label!r} replays, but to {scene_id!r}, not to the scene "
                "its label names: a scene on its way changed. Re-record it, or "
                "repair the witness file.",
                code="witness-astray",
                scene=scene_id,
            )
        )
    for scene_id in sorted(reach.linked):
        if scene_id in reach.dead:
            keys = reach.dead[scene_id]
            if keys is not None:
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene '{scene_id}' is linked in the graph but never "
                        f"reached in play -- even tracking only {_keys(keys)}, "
                        "no route leads there",
                        code="ghost-scene",
                        scene=scene_id,
                    )
                )
            continue
        if scene_id in reach.unconfirmed:
            kind = "ending" if not story.scenes[scene_id].choices else "scene"
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"could not confirm that {kind} '{scene_id}' can ever be "
                    f"reached: {reach.unconfirmed[scene_id]}. If it is reachable, "
                    "keep a route to it in the story's witness file "
                    "(witnesses.json).",
                    code=f"unconfirmed-{kind}",
                    scene=scene_id,
                )
            )
            continue
        for index, choice in enumerate(story.scenes[scene_id].choices):
            target = (scene_id, index)
            if target in reach.dead and reach.dead[target] is not None:
                keys = reach.dead[target]
                assert keys is not None
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"scene '{scene_id}' choice {index} ({choice.label!r}) can "
                        f"never be selected -- even tracking only {_keys(keys)}, "
                        "no state offers it",
                        code="dead-choice",
                        scene=scene_id,
                        choice=index,
                    )
                )
            elif target in reach.unconfirmed:
                findings.append(
                    Finding(
                        Severity.WARNING,
                        f"could not confirm that '{scene_id}' choice {index} "
                        f"({choice.label!r}) can ever be chosen: "
                        f"{reach.unconfirmed[target]}. If it can, record a route "
                        "that takes it in the story's witness file "
                        "(witnesses.json).",
                        code="unconfirmed-choice",
                        scene=scene_id,
                        choice=index,
                    )
                )
    endings = [s for s in reach.linked if not story.scenes[s].choices]
    if not reach.endings and reach.scope is None:
        if endings and all(s in reach.dead for s in endings):
            findings.append(
                Finding(
                    Severity.ERROR,
                    "no path through the story reaches an ending (every route "
                    "loops forever)",
                    code="no-ending",
                )
            )
        else:
            findings.append(
                Finding(
                    Severity.ERROR,
                    "no ending could be confirmed reachable. Keep a route to "
                    "one in the story's witness file (witnesses.json).",
                    code="no-ending-confirmed",
                )
            )
    return findings


def _depths(story: Story) -> dict[str, int]:
    """Each statically reachable scene's distance from the start, in moves."""
    depth = {story.start: 0}
    frontier = [story.start]
    while frontier:
        nxt: list[str] = []
        for scene_id in frontier:
            for choice in story.scenes[scene_id].choices:
                if choice.goto not in depth:
                    depth[choice.goto] = depth[scene_id] + 1
                    nxt.append(choice.goto)
        frontier = nxt
    return depth
