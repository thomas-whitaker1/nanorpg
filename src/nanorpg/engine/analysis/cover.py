"""Witness generation: a seeded coverage search that writes routes.

A ``"check": "regions"`` story proves a scene or choice reachable only by a
route the real engine replays to it (:mod:`.reach`). On a story of
hundreds of scenes the slice search cannot find most of them in time.
:func:`cover` finds them instead, playing the real engine throughout -- every
route it returns has been replayed, so it is a proof as it stands:

1. **Broad play.** Simulated players, each with its own random taste for
   every flag, item and var (and for the endings), play the story from the
   start, greedily taking what they like best. A player avoids a scene the
   more it has already stood there, so a loop that changes nothing is left.
2. **Search for what is left.** Each target no route has reached yet (a
   scene, or a choice that must be *offered*) gets an archive search over
   real states, in the manner of Go-Explore: states are filed under a cell --
   their scene and the values of the few keys that decide the target (what
   its own condition reads, what the ways into its scene read, and one step
   further back: what gates the choices that write those keys). Every state
   any route so far stood in is a checkpoint the archive starts from. The
   search repeatedly picks a promising cell (a state close to the target in
   the static graph whose keys satisfy most of what the target needs, least
   often picked first among equals), plays a few dozen random moves from it,
   and files every new state it passes. Reaching the target ends it.
3. **Beam.** A target two archive passes missed -- typically one needing a
   player who specialized hard and early, like a var high enough at a late
   scene -- gets a beam search before the last, deepest pass: from
   the start (then, failing that, from the checkpoints), every move from
   every kept state is played, and at
   each depth only the :data:`BEAM_WIDTH` states per scene that best
   satisfy the target are kept -- its own gate first, then the ways into
   its scene, then the gates of the choices that would move those closer.
   A var only ever ``set`` is a code, not an amount, so being near its
   value earns nothing. It spends nothing on randomness, so it walks the
   long specialist ways a random explorer drifts off.
4. **Merge.** Of every route found, a greedy pick keeps the fewest that
   confirm everything the routes reach between them, beyond what the given
   witnesses already confirm.

Deterministic: every choice is drawn from one ``random.Random(seed)``, and
nothing iterates a set in hash order. Analysis only -- never imported at play
time. What stays unconfirmed is returned by name; it may be dead, or only
beyond the budget, and :func:`~.reach.confirm` decides which.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import random
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from nanorpg.engine.analysis.reach import Replay, replay
from nanorpg.engine.models import Choice, Condition, Effect, Story
from nanorpg.engine.state import (
    GameState,
    available_choices,
    commit_choice,
    compare,
    counted,
    start_state,
)
from nanorpg.engine.validator import reachable_scenes

__all__ = [
    "BEAM_DEPTH",
    "BEAM_WIDTH",
    "COVER_PLAYS",
    "COVER_TRIES",
    "Coverage",
    "cover",
]

#: The most broad plays from the start, before any target is searched for.
COVER_PLAYS: Final = 20000

#: Broad plays go on in batches of this many while a batch confirms more.
_BATCH: Final = 1000

#: The most known states of one scene a search starts from.
_PER_SCENE: Final = 64

#: Archive picks spent on one target in the first pass; each later pass (of
#: three) spends :data:`_ESCALATE` times as many on what is still left.
COVER_TRIES: Final = 2000

_ESCALATE: Final = 4

#: Random moves played from each picked state.
_EXPLORE_STEPS: Final = 50

#: A broad player standing in one scene this often is going round in circles,
#: and stops (so a story with no endings, or a loop, still ends a play).
_LOOP: Final = 25

#: How many cells a pick draws from, taking the least tried.
_DRAW: Final = 32

#: How many ways into a target's scene are read for what decides it.
_WAYS: Final = 8

#: One step further back (the last pass): how many choices writing each key,
#: and ways into each of their scenes, are read.
_WRITERS: Final = 4

#: A var's value in a cell is clamped to this range: past it, more is the same.
_CLAMP: Final = 9

#: The beam pass: states kept per scene at each depth, and the most moves.
BEAM_WIDTH: Final = 4
BEAM_DEPTH: Final = 1000

#: Beam moves that count as one play: each is scored, so ten cost about what
#: one archive pick of :data:`_EXPLORE_STEPS` random moves does.
_BEAM_MOVES: Final = 10

#: A target: a scene id, or a ``(scene id, choice index)`` pair.
Target = str | tuple[str, int]


@dataclass
class Coverage:
    """What :func:`cover` found.

    ``routes`` are the new routes chosen, by label: an ending's id for a route
    that ends there and names no ending already labelled, else ``cover_NNN``.
    ``scenes`` and ``choices`` are confirmed by the given witnesses and the new
    routes together; ``missing`` lists every statically reachable target
    neither confirms, nearest the start first. ``plays`` counts the plays and
    archive picks spent; ``exhausted`` is true when a budget stopped the
    search before it tried everything.
    """

    routes: dict[str, tuple[int, ...]] = field(default_factory=dict)
    scenes: frozenset[str] = frozenset()
    choices: frozenset[tuple[str, int]] = frozenset()
    missing: tuple[Target, ...] = ()
    plays: int = 0
    exhausted: bool = False


def _copy(state: GameState) -> GameState:
    return GameState(
        state.scene,
        set(state.flags),
        list(state.inventory),
        dict(state.vars),
        set(state.consumed),
    )


def _move(story: Story, state: GameState, index: int) -> None:
    scene = story.scenes[state.scene]
    commit_choice(scene, index, state)
    state.scene = scene.choices[index].goto


@dataclass
class _Cell:
    """One archive entry: the first state filed under a cell, and how often
    a search has started from it."""

    shortfall: float
    order: int
    route: tuple[int, ...]
    state: GameState
    picked: int = 0

    def rank(self) -> tuple[float, int]:
        return (self.shortfall, self.order)


@dataclass(frozen=True)
class _Keys:
    """The flags, items and vars a cell records, in a fixed order."""

    flags: tuple[str, ...]
    items: tuple[str, ...]
    vars: tuple[str, ...]

    def cell(self, state: GameState) -> tuple[object, ...]:
        return (
            state.scene,
            tuple(f in state.flags for f in self.flags),
            tuple(i in state.inventory for i in self.items),
            tuple(
                max(-_CLAMP, min(_CLAMP, int(state.vars.get(v, 0)))) for v in self.vars
            ),
        )


def _closeness(
    condition: Condition, state: GameState, labels: frozenset[str] = frozenset()
) -> float:
    """How much of ``condition`` holds in ``state``, from 0 to 1.

    Each part counts alike; a var comparison that fails earns a little for
    being near its threshold, so a search can climb toward it.
    """
    parts: list[float] = []
    parts += [float(f in state.flags) for f in condition.all_flags]
    if condition.any_flags:
        parts.append(float(any(f in state.flags for f in condition.any_flags)))
    parts += [float(f not in state.flags) for f in condition.none_flags]
    parts += [float(i in state.inventory) for i in condition.items]
    for check in condition.var_checks:
        value = state.vars.get(check.name, 0)
        if compare(check.op, value, check.value):
            parts.append(1.0)
        elif check.name in labels:
            parts.append(0.0)
        else:
            parts.append(0.5 / (1.0 + abs(value - check.value)))
    if condition.count is not None:
        total = counted(condition.count, state)
        parts.append(float(all(compare(o, total, v) for o, v in condition.count.ops)))
    return sum(parts) / len(parts) if parts else 1.0


class _Cover:
    """The shared state of one :func:`cover` run."""

    def __init__(self, story: Story, seed: int) -> None:
        self.story = story
        self.rng = random.Random(seed)
        self.linked = reachable_scenes(story)
        self.endings = frozenset(s for s, sc in story.scenes.items() if not sc.choices)
        self.into: dict[str, list[tuple[str, int, Choice]]] = {}
        self.writes: dict[tuple[str, str], list[tuple[str, int, Choice]]] = {}
        for sid in sorted(story.scenes):
            for i, choice in enumerate(story.scenes[sid].choices):
                self.into.setdefault(choice.goto, []).append((sid, i, choice))
                for key in _writes(choice.effect):
                    self.writes.setdefault(key, []).append((sid, i, choice))
        self.flags = sorted({k[1] for k in self.writes if k[0] == "flag"})
        self.items = sorted({k[1] for k in self.writes if k[0] == "item"})
        self.vars = sorted({k[1] for k in self.writes if k[0] == "var"})
        #: Vars only ever ``set``: codes, not amounts, so nearness means nothing.
        self.labels = frozenset(
            name
            for name in self.vars
            if all(
                op.op == "set"
                for _s, _i, choice in self.writes[("var", name)]
                for op in _effect(choice).var_ops
                if op.name == name
            )
        )
        self.scenes: set[str] = set()
        self.choices: set[tuple[str, int]] = set()
        #: Every route found, with what its replay confirmed.
        self.found: list[tuple[tuple[int, ...], Replay]] = []
        #: Every state a route stood in, with the route to it, by scene: where
        #: a search may start.
        self.checkpoints: dict[
            str, dict[object, tuple[tuple[int, ...], GameState]]
        ] = {}
        self.plays = 0
        self.distances: dict[str, dict[str, int]] = {}
        self.depth: dict[str, int] | None = None
        #: Set when a beam search stopped because the budget ran out.
        self.spent = False

    # -- bookkeeping ------------------------------------------------------- #

    def credit(self, route: Sequence[int], *, keep: bool = True) -> bool:
        """Replay ``route``; record what it confirms. True if it confirmed more."""
        route = tuple(route)
        played = replay(self.story, route)
        gained = not (played.visited <= self.scenes and played.offered <= self.choices)
        self.scenes |= played.visited
        self.choices |= played.offered
        if keep and gained:
            self.found.append((route, played))
        if gained:
            taken = route if played.blocked is None else route[: played.blocked[0]]
            state = start_state(self.story)
            self.checkpoint((), state)
            for step, index in enumerate(taken):
                _move(self.story, state, index)
                self.checkpoint(taken[: step + 1], state)
        return gained

    def checkpoint(self, route: tuple[int, ...], state: GameState) -> None:
        """Keep ``state`` (reached by ``route``) to search from, once per state."""
        known = self.checkpoints.setdefault(state.scene, {})
        exact = (
            frozenset(state.flags),
            tuple(state.inventory),
            tuple(sorted(state.vars.items())),
            frozenset(state.consumed),
        )
        if exact not in known:
            known[exact] = (route, _copy(state))

    def settled(self, target: Target) -> bool:
        if isinstance(target, str):
            return target in self.scenes
        return target in self.choices

    def left(self) -> list[Target]:
        """Every target not yet confirmed, nearest the start first: a route
        found to one leaves states to start the search for the next from."""
        depth = self.distance_from_start()
        found: list[tuple[int, int, str, int, Target]] = []
        for sid in self.linked:
            if sid not in self.scenes:
                found.append((depth[sid], 0, sid, 0, sid))
            for i in range(len(self.story.scenes[sid].choices)):
                if (sid, i) not in self.choices:
                    found.append((depth[sid], 1, sid, i, (sid, i)))
        return [entry[-1] for entry in sorted(found)]

    def distance_from_start(self) -> dict[str, int]:
        """Each statically reachable scene's distance in moves from the start."""
        if self.depth is None:
            depth = {self.story.start: 0}
            queue = deque([self.story.start])
            while queue:
                here = queue.popleft()
                for choice in self.story.scenes[here].choices:
                    if choice.goto not in depth:
                        depth[choice.goto] = depth[here] + 1
                        queue.append(choice.goto)
            self.depth = depth
        return self.depth

    def distance(self, scene: str) -> dict[str, int]:
        """Each scene's distance in moves to ``scene`` in the static graph."""
        found = self.distances.get(scene)
        if found is None:
            found = {scene: 0}
            queue = deque([scene])
            while queue:
                here = queue.popleft()
                for sid, _i, _choice in self.into.get(here, []):
                    if sid not in found:
                        found[sid] = found[here] + 1
                        queue.append(sid)
            self.distances[scene] = found
        return found

    # -- broad play -------------------------------------------------------- #

    def broad(self, plays: int) -> None:
        """Up to ``plays`` broad plays, stopping after a batch that adds nothing."""
        while plays > 0:
            gained = False
            for _ in range(min(plays, _BATCH)):
                self.plays += 1
                gained = self.credit(self.play_once()) or gained
            plays -= _BATCH
            if not gained:
                return

    def play_once(self) -> tuple[int, ...]:
        """One simulated player, from the start to an ending -- or until it
        stands in one scene :data:`_LOOP` times, going round in circles."""
        rng = self.rng
        story = self.story
        taste = {("flag", f): _taste(rng) for f in self.flags}
        taste.update({("item", i): _taste(rng) for i in self.items})
        taste.update({("var", v): rng.uniform(-0.5, 2.0) for v in self.vars})
        ending_bias = rng.choice((0.0, 0.3, 1.0))
        endings = {
            e: rng.uniform(-1.0, 1.0) * ending_bias * 1e6 for e in sorted(self.endings)
        }
        state = start_state(story)
        route: list[int] = []
        stood: dict[str, int] = {}
        while True:
            scene = story.scenes[state.scene]
            stood[scene.id] = stood.get(scene.id, 0) + 1
            offered = available_choices(scene, state)
            if not offered or stood[scene.id] > _LOOP:
                break
            best = max(
                offered,
                key=lambda pair: (
                    endings[pair[1].goto]
                    if pair[1].goto in endings
                    else _liking(pair[1].effect, state, taste)
                    + rng.uniform(0.0, 1.5)
                    - 3.0 * stood.get(pair[1].goto, 0)
                ),
            )
            route.append(best[0])
            _move(story, state, best[0])
        return tuple(route)

    # -- archive search ---------------------------------------------------- #

    def seek(self, target: Target, tries: int, deep: bool = False) -> bool:
        """Search for a route to ``target`` with ``tries`` archive picks;
        credit it and say whether one was found. ``deep`` files states by
        what decides the target one step further back too (see
        :meth:`needs`): more cells, for a target that needs a long way
        round."""
        story = self.story
        rng = self.rng
        scene_id = target if isinstance(target, str) else target[0]
        near = self.distance(scene_id)
        needs = self.needs(target, deep)
        keys = self.keys(needs)

        def promise(state: GameState) -> float:
            return _mean(needs, state) - 0.01 * near[state.scene]

        archive: set[tuple[object, ...]] = set()
        #: The archive's cells, most promising first (first filed among equals).
        ranked: list[_Cell] = []

        def file(route: tuple[int, ...], state: GameState) -> None:
            if state.scene not in near:
                return
            cell = keys.cell(state)
            if cell not in archive:
                archive.add(cell)
                entry = _Cell(-promise(state), len(archive), route, _copy(state))
                bisect.insort(ranked, entry, key=_Cell.rank)

        for scene in near:
            known = self.checkpoints.get(scene, {}).values()
            for route, state in itertools.islice(known, _PER_SCENE):
                file(route, state)
        # Never empty: the start leads to every target, and is a checkpoint.
        for _attempt in range(tries):
            # The least tried of a few cells drawn at random (Go-Explore):
            # novelty, not promise, finds the long ways round.
            sample = [ranked[rng.randrange(len(ranked))] for _ in range(_DRAW)]
            chosen = min(sample, key=lambda c: (c.picked, c.shortfall))
            chosen.picked += 1
            path = list(chosen.route)
            state = _copy(chosen.state)
            self.plays += 1
            for _ in range(_EXPLORE_STEPS):
                offered = available_choices(story.scenes[state.scene], state)
                if not offered:
                    break
                onward = [
                    pair
                    for pair in offered
                    if pair[1].goto not in self.endings or pair[1].goto == target
                ] or offered
                index = rng.choice(onward)[0]
                path.append(index)
                _move(story, state, index)
                if self.arrived(target, state):
                    self.credit(self.onward(path, state, target))
                    return True
                file(tuple(path), state)
        return False

    def beam(self, target: Target, budget: int | None = None) -> bool:
        """Search for ``target`` breadth-first, keeping the :data:`BEAM_WIDTH`
        states per scene that best satisfy it at each depth (its own gate,
        then its scene's ways in, then :meth:`helpers`); credit a route
        found and say whether there was one. Every :data:`_BEAM_MOVES` moves
        played count as one play against ``budget``.

        First from the start alone: the checkpoints are where random play
        went, and seeding the beam with them crowds out the specialist it
        is there to find (on the 840-scene story, from the start it found
        all six targets two archive passes left, in half the time it took
        from the checkpoints to find five). Then, if that fails, from the
        best checkpoints of each scene: a target behind another the search
        already reached (a lay rank 4 at the epilogue, once some route has
        knelt as Prefect) starts where that route stood.
        """
        story = self.story
        scene_id = target if isinstance(target, str) else target[0]
        own = (
            list(story.scenes[scene_id].choices[target[1]].gates)
            if not isinstance(target, str)
            else []
        )
        ways = list(dict.fromkeys(self.needs(target, False)))
        further = self.helpers(ways)
        labels = self.labels

        def score(state: GameState) -> tuple[float, ...]:
            return (
                _mean(own, state, labels),
                _mean(ways, state, labels),
                _mean(further, state, labels),
            )

        near = self.distance(scene_id)
        start: list[tuple[tuple[int, ...], GameState]] = [((), start_state(story))]
        seeds: dict[str, list[_Ranked]] = {}
        for scene in sorted(near):
            for route, state in self.checkpoints.get(scene, {}).values():
                seeds.setdefault(scene, []).append((score(state), route, state))
        return self.sweep(target, start, score, budget) or (
            not self.spent and self.sweep(target, _best(seeds), score, budget)
        )

    def sweep(
        self,
        target: Target,
        frontier: list[tuple[tuple[int, ...], GameState]],
        score: Callable[[GameState], tuple[float, ...]],
        budget: int | None,
    ) -> bool:
        """One beam search from ``frontier`` (see :meth:`beam`)."""
        story = self.story
        near = self.distance(target if isinstance(target, str) else target[0])
        seen = {_digest(state) for _route, state in frontier}
        moves = 0
        for _depth in range(BEAM_DEPTH):
            groups: dict[str, list[_Ranked]] = {}
            for route, state in frontier:
                for index, _choice in available_choices(
                    story.scenes[state.scene], state
                ):
                    after = _copy(state)
                    _move(story, after, index)
                    moves += 1
                    path = (*route, index)
                    if self.arrived(target, after):
                        self.plays += moves // _BEAM_MOVES
                        self.credit(self.onward(list(path), after, target))
                        return True
                    digest = _digest(after)
                    if after.scene not in near or digest in seen:
                        continue
                    seen.add(digest)
                    groups.setdefault(after.scene, []).append(
                        (score(after), path, after)
                    )
            self.plays += moves // _BEAM_MOVES
            moves %= _BEAM_MOVES
            if budget is not None and self.plays >= budget:
                self.spent = True
                return False
            frontier = _best(groups)
            if not frontier:
                return False
        return False

    def arrived(self, target: Target, state: GameState) -> bool:
        """Whether ``state`` stands at ``target``: in its scene, or offered it."""
        if isinstance(target, str):
            return state.scene == target
        return state.scene == target[0] and any(
            i == target[1]
            for i, _c in available_choices(self.story.scenes[state.scene], state)
        )

    def onward(self, path: list[int], state: GameState, target: Target) -> list[int]:
        """``path`` (arrived at ``target``) taking it, if a choice, and played
        on a while at random: the states past a target are where the search
        for the next one often starts."""
        story = self.story
        if not isinstance(target, str):
            path.append(target[1])
            _move(story, state, target[1])
        for _ in range(_EXPLORE_STEPS):
            offered = available_choices(story.scenes[state.scene], state)
            if not offered:
                break
            index = self.rng.choice(offered)[0]
            path.append(index)
            _move(story, state, index)
        return path

    def needs(self, target: Target, deep: bool) -> list[Condition]:
        """What decides ``target``: its own gates and its scene's ways in --
        and, ``deep``, what gates the choices writing what those read, and
        the ways into their scenes: one step further back."""
        story = self.story
        scene_id = target if isinstance(target, str) else target[0]
        found: list[Condition] = []
        if not isinstance(target, str):
            found += story.scenes[scene_id].choices[target[1]].gates
        for _sid, _i, choice in self.into.get(scene_id, [])[:_WAYS]:
            found += choice.gates
        if not deep:
            return found
        further: list[Condition] = []
        for condition in found:
            for key in _reads(condition):
                for sid, _i, choice in self.writes.get(key, [])[:_WRITERS]:
                    further += choice.gates
                    for _s, _j, way in self.into.get(sid, [])[:_WRITERS]:
                        further += way.gates
        return found + further

    def helpers(self, needs: Sequence[Condition]) -> list[Condition]:
        """What gates the choices that would move ``needs`` toward holding --
        setting a flag one needs set, a var toward its threshold -- and the
        ways into their scenes: the beam's step further back. Unlike
        :meth:`needs`, a writer that would only undo a need is left out."""
        found: list[Condition] = []
        for condition in needs:
            for key in _reads(condition):
                for sid, _i, choice in self.writes.get(key, []):
                    if _helps(_effect(choice), condition, key):
                        found += choice.gates
                        for _s, _j, way in self.into.get(sid, [])[:_WAYS]:
                            found += way.gates
        return list(dict.fromkeys(found))

    def keys(self, needs: Iterable[Condition]) -> _Keys:
        flags: set[str] = set()
        items: set[str] = set()
        names: set[str] = set()
        for condition in needs:
            flags.update(condition.read_flags())
            items.update(condition.read_items())
            names.update(condition.read_vars())
        return _Keys(tuple(sorted(flags)), tuple(sorted(items)), tuple(sorted(names)))

    # -- merge ------------------------------------------------------------- #

    def merge(
        self, base_scenes: frozenset[str], base_choices: frozenset[tuple[str, int]]
    ) -> list[tuple[tuple[int, ...], Replay]]:
        """The fewest found routes (greedily) confirming all they confirm."""
        scenes, choices = set(base_scenes), set(base_choices)
        pool = list(self.found)
        chosen: list[tuple[tuple[int, ...], Replay]] = []
        while pool:
            gains = [
                len(p.visited - scenes) + len(p.offered - choices) for _r, p in pool
            ]
            best = max(range(len(pool)), key=lambda k: (gains[k], -k))
            if gains[best] == 0:
                break
            route, played = pool.pop(best)
            chosen.append((route, played))
            scenes |= played.visited
            choices |= played.offered
        return chosen


#: A beam's candidate: its score, the route to it, and the state.
_Ranked = tuple[tuple[float, ...], tuple[int, ...], GameState]


def _best(found: dict[str, list[_Ranked]]) -> list[tuple[tuple[int, ...], GameState]]:
    """The :data:`BEAM_WIDTH` best-scored states of each scene, scenes in id
    order, first found first among equals: the beam's next frontier."""
    return [
        (path, state)
        for scene in sorted(found)
        for _score, path, state in sorted(
            found[scene], key=lambda entry: tuple(-x for x in entry[0])
        )[:BEAM_WIDTH]
    ]


def _digest(state: GameState) -> bytes:
    """A short fingerprint of everything in ``state``, the same in every run."""
    exact = repr(
        (
            state.scene,
            sorted(state.flags),
            sorted(state.inventory),
            sorted(state.vars.items()),
            sorted(state.consumed),
        )
    )
    return hashlib.blake2b(exact.encode(), digest_size=16).digest()


def _taste(rng: random.Random) -> float:
    """A player's liking for setting one flag: mild, or now and then strong."""
    if rng.random() < 0.1:
        return rng.choice((-40.0, 40.0))
    return rng.uniform(-3.0, 3.0)


def _writes(effect: Effect | None) -> list[tuple[str, str]]:
    if effect is None:
        return []
    return [
        *(("flag", name) for name, _value in effect.set_flags),
        *(("item", name) for name in (*effect.add_items, *effect.remove_items)),
        *(("var", op.name) for op in effect.var_ops),
    ]


def _effect(choice: Choice) -> Effect:
    """A writer's effect: a choice is filed as a writer only for its effect."""
    assert choice.effect is not None
    return choice.effect


def _helps(effect: Effect, condition: Condition, key: tuple[str, str]) -> bool:
    """Whether ``effect``'s write of ``key`` can bring ``condition`` closer."""
    kind, name = key
    if kind == "flag":
        wanted = name not in condition.none_flags
        return any(value == wanted for flag, value in effect.set_flags if flag == name)
    if kind == "item":
        return name in effect.add_items
    checks = [c for c in condition.var_checks if c.name == name]
    for op in effect.var_ops:
        if op.name != name:
            continue
        for check in checks:
            if op.op == "set":
                if compare(check.op, op.value, check.value):
                    return True
            elif check.op in ("eq", "ne") or (op.value > 0) == (
                check.op in ("gt", "gte")
            ):
                return True
    return False


def _reads(condition: Condition) -> list[tuple[str, str]]:
    return [
        *(("flag", n) for n in condition.read_flags()),
        *(("item", n) for n in condition.read_items()),
        *(("var", n) for n in condition.read_vars()),
    ]


def _liking(
    effect: Effect | None, state: GameState, taste: dict[tuple[str, str], float]
) -> float:
    """How much a player with ``taste`` likes what ``effect`` would change."""
    if effect is None:
        return 0.0
    total = 0.0
    for name, value in effect.set_flags:
        if value != (name in state.flags):
            total += taste[("flag", name)] * (1 if value else -1)
    for item in effect.add_items:
        if item not in state.inventory:
            total += taste[("item", item)]
    for item in effect.remove_items:
        if item in state.inventory:
            total -= taste[("item", item)]
    for op in effect.var_ops:
        now = state.vars.get(op.name, 0)
        after = op.value if op.op == "set" else now + op.value
        total += taste[("var", op.name)] * (after - now)
    return total


def _mean(
    needs: Sequence[Condition], state: GameState, labels: frozenset[str] = frozenset()
) -> float:
    """How much of what a target needs holds in ``state``, from 0 to 1."""
    if not needs:
        return 1.0
    return sum(_closeness(c, state, labels) for c in needs) / len(needs)


def cover(
    story: Story,
    *,
    witnesses: Iterable[tuple[str, Sequence[int]]] = (),
    seed: int = 0,
    plays: int = COVER_PLAYS,
    tries: int = COVER_TRIES,
    budget: int | None = None,
) -> Coverage:
    """Search for routes confirming every scene and choice of ``story``.

    ``witnesses`` (``(label, route)`` pairs) are replayed first and count as
    confirmed; their labels are never reused. Up to ``plays`` broad plays come
    next, then three passes over the targets still unconfirmed, nearest the
    start first: the first spends ``tries`` archive picks on each, each later
    one :data:`_ESCALATE` times as many, with a beam search for each
    target still left before the last (:meth:`_Cover.beam`). ``budget``
    bounds the plays and picks in all: past it the search stops, says so
    (``exhausted``), and names what is left -- still deterministic. Assumes
    the graph validates.
    """
    search = _Cover(story, seed)
    labels: set[str] = set()
    for label, route in witnesses:
        labels.add(label)
        search.credit(route, keep=False)
    base_scenes, base_choices = frozenset(search.scenes), frozenset(search.choices)
    search.credit(())
    search.broad(plays if budget is None else min(plays, budget))
    # None is the beam pass: dearer per target than an archive pass, so it
    # waits for the few the first two leave, but before the deepest.
    passes = (
        (tries, False),
        (tries * _ESCALATE, False),
        None,
        (tries * _ESCALATE**2, True),
    )
    exhausted = False
    for stage in passes:
        for target in search.left():
            left = None if budget is None else budget - search.plays
            if left is not None and left <= 0:
                exhausted = True
                break
            if search.settled(target):
                continue
            if stage is None:
                search.beam(target, budget)
            else:
                picks, deep = stage
                search.seek(target, picks if left is None else min(picks, left), deep)
    routes: dict[str, tuple[int, ...]] = {}
    number = 0
    for route, played in search.merge(base_scenes, base_choices):
        label = played.scene
        if not played.ended or label in labels:
            number += 1
            while f"cover_{number:03d}" in labels:
                number += 1
            label = f"cover_{number:03d}"
        labels.add(label)
        routes[label] = route
    return Coverage(
        routes,
        frozenset(search.scenes),
        frozenset(search.choices),
        tuple(search.left()),
        search.plays,
        exhausted,
    )
