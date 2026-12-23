"""Region summaries, compared against a stub contract: ``--against``.

A region's **summary** is what it can do: for each arrival state, the set of
**outcomes** -- the exit it leaves by (or the ending it reaches) and the net
effect on the keys the rest of the story reads. The net effect of a path is
itself an effect (the last write to a flag wins; ``inc`` adds up; ``set``
overwrites), so one outcome is one choice of a *stub scene*: ``{"if":
<arrival>, "effect": <net effect>, "goto": <exit>}``. A stub written in
advance, in a skeleton story, is therefore a contract, and a finished region
conforms when its summary **equals** the stub's: no
outcome the stub does not allow, none it promises missing.

**Rows.** Several regions -- a venue's beats -- may share one contract row
(``"row"`` on each region, defaulting to its own id). A row is entered at the
region whose id is the row's name; its scenes are every member of the row's
regions, and its exits every exit that is not another region of the row. It
is compared, as one, with the skeleton's region of that name -- played from
its own entry and from every other region of it that a scene outside the
row leads into (a venue's beats, each entered from the hub, are each a
way in, and a beat's outcomes are part of the contract), each such member's
declaration held to its stub's too.

**How it is computed.** Both stories are summarised over the *same* arrival
states: every valuation of what either side reads on arrival, a var cut at
both sides' thresholds (:mod:`.regions` supplies the classes). Each side then
plays its row out from each arrival -- every consumed state of its own
one-time choices inside, both ways -- with the real engine, tracking the net
effect alongside, until every path has left or ended. Vars are exact here (an
observed value must never be saturated), so a loop that keeps changing a
summarised key cannot be summarised: that is reported, not guessed. The
soft-lock proof does not depend on any of this.

**Summary keys** are the keys a member writes that something outside the row
reads: a choice condition (``if``, ``when``), a paragraph, a term, an addon's
display, or another region's ``assume``.
"""

from __future__ import annotations

import itertools
from collections import deque
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace

from nanorpg.engine.analysis.domains import (
    FLAG,
    ITEM,
    ONCE,
    Key,
    VarFacts,
    condition_keys,
    exclusives,
    never_set,
    number,
    var_facts,
)
from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.analysis.regions import (
    REGION_STARTS_CAP,
    Arrival,
    _steps,
    _thresholds,
    _var_domain,
    arrival_bits,
    declared_regions,
    live_at_entry,
    members,
)
from nanorpg.engine.analysis.walk import DEFAULT_MAX_STATES
from nanorpg.engine.extensions import build_addons
from nanorpg.engine.models import Condition, Effect, Region, Story
from nanorpg.engine.state import GameState, available_choices, commit_choice

__all__ = [
    "Outcome",
    "Row",
    "as_contract",
    "compare_contracts",
    "row_of",
    "rows",
    "summarize",
]

_VAR = "var"


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Row:
    """One contract row: the regions sharing it, composed into one."""

    name: str
    regions: tuple[str, ...]
    entry: Region | None
    inside: frozenset[str] = frozenset()
    exits: tuple[str, ...] = ()


def rows(story: Story) -> dict[str, Row]:
    """Every contract row ``story`` declares, by name, in name order."""
    declared = declared_regions(story)
    grouped: dict[str, list[str]] = {}
    for entry, region in declared.items():
        grouped.setdefault(region.row or entry, []).append(entry)
    found: dict[str, Row] = {}
    for name in sorted(grouped):
        ids = tuple(grouped[name])
        inside = frozenset().union(*(members(story, e) for e in ids))
        exits = tuple(
            dict.fromkeys(x for e in ids for x in declared[e].exits if x not in ids)
        )
        found[name] = Row(name, ids, declared.get(name), inside, exits)
    return found


def row_of(story: Story, region: str) -> str:
    """The contract row the region entered at ``region`` belongs to."""
    return declared_regions(story)[region].row or region


def as_contract(story: Story) -> Story:
    """``story`` read as a contract: its state model, without its art.

    A skeleton is compared by what it can do, never by how it looks, so a
    contract copied without its ``art/`` folder must still load: every
    scene's art is dropped before the skeleton is validated.
    """
    scenes = {sid: replace(scene, art=None) for sid, scene in story.scenes.items()}
    return replace(story, scenes=scenes, art={})


# --------------------------------------------------------------------------- #
# Outcomes and net effects
# --------------------------------------------------------------------------- #

#: A net change to one key: a flag or item's last write (True/False), or a
#: var's ``("inc", d)`` / ``("set", k)``.
Change = bool | tuple[str, float]


@dataclass(frozen=True, order=True)
class Outcome:
    """How one path leaves a row: where, and what it changed that matters."""

    leave: str
    ending: bool
    effect: tuple[tuple[Key, Change], ...] = ()

    def text(self) -> str:
        """``leave by 'e1_autumn' having set 'rot_debt' and added 1 to 'court'``."""
        where = f"end at {self.leave!r}" if self.ending else f"leave by {self.leave!r}"
        parts = [_change_text(key, change) for key, change in self.effect]
        if not parts:
            return f"{where} changing nothing"
        listed = (
            ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]
        )
        return f"{where} having {listed}"


def _change_text(key: Key, change: Change) -> str:
    kind, name = key
    if kind == FLAG:
        return f"{'set' if change else 'cleared'} {name!r}"
    if kind == ITEM:
        return f"{'gained' if change else 'lost'} item {name!r}"
    assert isinstance(change, tuple)
    op, value = change
    if op == "set":
        return f"set {name!r} to {number(value)}"
    if value > 0:
        return f"added {number(value)} to {name!r}"
    return f"took {number(-value)} from {name!r}"


def _compose(
    net: Mapping[Key, Change], effect: Effect | None, keys: frozenset[Key]
) -> dict[Key, Change]:
    """``net`` followed by ``effect``, on ``keys`` only, in the engine's order."""
    out = dict(net)
    if effect is None:
        return out
    for name, value in effect.set_flags:
        if (FLAG, name) in keys:
            out[(FLAG, name)] = value
    for name in effect.add_items:
        if (ITEM, name) in keys:
            out[(ITEM, name)] = True
    for name in effect.remove_items:
        if (ITEM, name) in keys:
            out[(ITEM, name)] = False
    for op in effect.var_ops:
        key = (_VAR, op.name)
        if key not in keys:
            continue
        before = out.get(key)
        if op.op == "set":
            out[key] = ("set", op.value)
        elif isinstance(before, tuple):
            out[key] = (before[0], before[1] + op.value)
        else:
            out[key] = ("inc", op.value)
    return out


def _settled(net: Mapping[Key, Change]) -> tuple[tuple[Key, Change], ...]:
    """A net effect as an outcome carries it: no-op incs dropped, sorted."""
    return tuple(
        (key, change)
        for key, change in sorted(net.items(), key=lambda kv: kv[0])
        if change != ("inc", 0)
    )


# --------------------------------------------------------------------------- #
# Summary keys
# --------------------------------------------------------------------------- #


def summary_keys(story: Story, row: Row) -> frozenset[Key]:
    """The keys a member of ``row`` writes that something outside it reads."""
    written: set[Key] = set()
    for scene_id in row.inside:
        for choice in story.scenes[scene_id].choices:
            effect = choice.effect
            if effect is not None:
                written |= {(FLAG, n) for n, _v in effect.set_flags}
                written |= {
                    (ITEM, i) for i in (*effect.add_items, *effect.remove_items)
                }
                written |= {(_VAR, op.name) for op in effect.var_ops}
    read: set[Key] = set()

    def reads(condition: Condition | None) -> None:
        if condition is not None:
            read.update(condition_keys(condition))
            read.update((_VAR, n) for n in condition.read_vars())

    for scene_id, scene in story.scenes.items():
        if scene_id in row.inside:
            continue
        for choice in scene.choices:
            for gate in choice.gates:
                reads(gate)
        for paragraph in scene.paragraphs:
            reads(paragraph.condition)
    for term in story.terms:
        for case in term.cases:
            reads(case.condition)
    for entry, region in declared_regions(story).items():
        if entry not in row.regions:
            reads(region.assume)
    for addon in build_addons(story.addons):
        shown = addon.declared_state()
        read.update((_VAR, n) for n in shown.vars)
        read.update((FLAG, n) for n in shown.flags)
        if shown.inventory:
            read.update(k for k in written if k[0] == ITEM)
    return frozenset(written & read)


# --------------------------------------------------------------------------- #
# Summaries
# --------------------------------------------------------------------------- #


class SummaryUnfinished(Exception):
    """A row's play-out did not finish within its budget."""


def summarize(
    story: Story,
    row: Row,
    start: GameState,
    keys: frozenset[Key],
    budget: int,
) -> frozenset[Outcome]:
    """Every outcome of ``row`` played out from ``start``, an arrival state.

    Raises :class:`SummaryUnfinished` past ``budget`` states.
    """
    flags, items, var_names = _member_reads(story, row)
    seen: set[object] = set()
    queue: deque[tuple[GameState, dict[Key, Change]]] = deque([(start, {})])
    outcomes: set[Outcome] = set()
    while queue:
        state, net = queue.popleft()
        # An ending is never a member (see ``members``), but it is still where
        # the path ends, not a way on.
        there = story.scenes.get(state.scene)
        ending = there is not None and not there.choices
        if ending or state.scene not in row.inside:
            outcomes.add(Outcome(state.scene, ending, _settled(net)))
            continue
        scene = story.scenes[state.scene]
        for index, choice in available_choices(scene, state):
            after = GameState(
                state.scene,
                set(state.flags),
                list(state.inventory),
                dict(state.vars),
                set(state.consumed),
            )
            commit_choice(scene, index, after)
            after.scene = choice.goto
            # Only what the row's own conditions read can change its play.
            after.flags &= flags
            after.inventory = sorted(i for i in after.inventory if i in items)
            after.vars = {n: v for n, v in after.vars.items() if n in var_names}
            changed = _compose(net, choice.effect, keys)
            mark = (
                after.scene,
                frozenset(after.flags),
                tuple(after.inventory),
                tuple(sorted(after.vars.items())),
                frozenset(after.consumed),
                tuple(sorted(changed.items(), key=lambda kv: kv[0])),
            )
            if mark not in seen:
                seen.add(mark)
                if len(seen) > budget:
                    raise SummaryUnfinished
                queue.append((after, changed))
    return frozenset(outcomes)


def _member_reads(story: Story, row: Row) -> tuple[set[str], set[str], set[str]]:
    flags: set[str] = set()
    items: set[str] = set()
    names: set[str] = set()
    for scene_id in row.inside:
        for choice in story.scenes[scene_id].choices:
            for gate in choice.gates:
                flags.update(gate.read_flags())
                items.update(gate.read_items())
                names.update(gate.read_vars())
    return flags, items, names


# --------------------------------------------------------------------------- #
# Comparing a story with its skeleton
# --------------------------------------------------------------------------- #


@dataclass
class _Side:
    """One story's view of one row, ready to summarise."""

    story: Story
    row: Row
    once: tuple[str, ...] = ()
    outcomes: dict[int, set[Outcome]] = field(default_factory=dict)


def _reads_at(story: Story, row: Row, entry: str) -> frozenset[Key]:
    """What ``row``, entered at ``entry``, reads on arrival."""
    return live_at_entry(story, entry, row.inside).keys


def _declaration(row: Row) -> tuple[object, ...]:
    region = row.entry
    assert region is not None
    return (
        sorted(row.exits),
        sorted(region.reads_flags),
        sorted(region.reads_items),
        sorted(region.reads_vars),
        region.assume,
    )


def _member_declaration(region: Region) -> tuple[object, ...]:
    return (
        sorted(region.exits),
        sorted(region.reads_flags),
        sorted(region.reads_items),
        sorted(region.reads_vars),
        region.assume,
    )


def _entries(story: Story, skeleton: Story, mine: Row, theirs: Row) -> list[str]:
    """Where the row is compared from: its own entry, and every other region
    of it both sides declare that a choice outside the row leads into, on
    either side -- a venue's beats, each entered from the hub, are
    each a way the row can be played. A member reached only from inside the
    row is played out from where play enters the row."""
    entries = [mine.name]
    for region in sorted(set(mine.regions) & set(theirs.regions) - {mine.name}):
        if any(
            choice.goto == region
            for side, row in ((story, mine), (skeleton, theirs))
            for scene_id, scene in side.scenes.items()
            if scene_id not in row.inside
            for choice in scene.choices
        ):
            entries.append(region)
    return entries


def _arrivals(
    story: Story, skeleton: Story, mine: Row, theirs: Row, entry: str
) -> list[Arrival] | str:
    """Arrival states at ``entry`` common to both sides, or why they cannot
    be listed."""
    keys = _reads_at(story, mine, entry) | _reads_at(skeleton, theirs, entry)
    bits = sorted(k for k in keys if k[0] in (FLAG, ITEM))
    names = sorted(n for k, n in keys if k == _VAR)
    assume = declared_regions(story)[entry].assume
    pin = assume or Condition()
    options = arrival_bits(bits, assume, exclusives(story), never_set(story))
    if isinstance(options, int):
        return f"would be compared from {options} arrival states, too many"
    width = len(options)
    thresholds: dict[str, dict[float, set[str]]] = {}
    for side, row in ((story, mine), (skeleton, theirs)):
        for name, at in _thresholds(side, row.inside).items():
            for value, ops in at.items():
                thresholds.setdefault(name, {}).setdefault(value, set()).update(ops)
    steps = {
        name: _steps(story, mine.inside).get(name, [])
        + _steps(skeleton, theirs.inside).get(name, [])
        for name in names
    }
    facts = var_facts(story)
    domains: dict[str, tuple[tuple[float, str], ...]] = {}
    for name in names:
        domain = _var_domain(
            name,
            thresholds[name],
            [c for c in pin.var_checks if c.name == name],
            steps[name],
            facts.get(name, VarFacts()),
        )
        if domain.problem is not None:
            return domain.problem
        domains[name] = domain.options
        width *= domain.count
    if width > REGION_STARTS_CAP:
        return f"would be compared from {width} arrival states, too many"
    arrivals: list[Arrival] = []
    for found in options:
        for chosen in itertools.product(*(domains[n] for n in names)):
            arrivals.append(
                Arrival(
                    found,
                    {n: v for n, (v, _t) in zip(names, chosen, strict=True)},
                    {n: t for n, (_v, t) in zip(names, chosen, strict=True)},
                )
            )
    return arrivals


def _starts(side: _Side, arrival: Arrival, entry: str) -> Iterator[GameState]:
    """Every start state on this side for ``arrival`` at ``entry``: its once
    bits both ways."""
    for taken in itertools.product((False, True), repeat=len(side.once)):
        yield GameState(
            scene=entry,
            flags={n for k, n in arrival.bits if k == FLAG},
            inventory=sorted(n for k, n in arrival.bits if k == ITEM),
            vars=dict(arrival.values),
            consumed={key for key, on in zip(side.once, taken, strict=True) if on},
        )


def _once_bits(story: Story, row: Row, entry: str) -> tuple[str, ...]:
    live = _reads_at(story, row, entry)
    return tuple(sorted(n for k, n in live if k == ONCE))


def compare_contracts(
    story: Story,
    skeleton: Story,
    *,
    max_states: int = DEFAULT_MAX_STATES,
    only: Collection[str] | None = None,
) -> list[Finding]:
    """Every way ``story``'s regions differ from ``skeleton``'s stubs.

    For each row both declare: the declarations must be equal, then the
    summaries. A row only the skeleton has is reported missing; a row only
    the story has is new work and is not compared. ``only`` narrows the
    comparison to the rows named.
    """
    mine_rows, their_rows = rows(story), rows(skeleton)
    declared = declared_regions(story)
    findings: list[Finding] = []
    for name, theirs in their_rows.items():
        if only is not None and name not in only:
            continue
        mine = mine_rows.get(name)
        if mine is None:
            findings.append(
                Finding(
                    Severity.WARNING,
                    f"the skeleton has region {name!r}, which the story does not "
                    "declare",
                    code="contract-region-missing",
                )
            )
            continue
        # A row is played from the regions both sides declare, so a member
        # region the story lost would otherwise go unnoticed. (One the
        # story puts in another row is that row's difference.)
        findings += [
            Finding(
                Severity.WARNING,
                f"the skeleton's row {name!r} has region {member!r}, which the "
                "story does not declare",
                code="contract-region-missing",
                scene=member,
            )
            for member in theirs.regions
            if member not in declared
        ]
        findings += _compare_row(story, skeleton, mine, theirs, max_states)
    return findings


def _compare_row(
    story: Story, skeleton: Story, mine: Row, theirs: Row, max_states: int
) -> list[Finding]:
    name = mine.name
    for label, row in (("story", mine), ("skeleton", theirs)):
        if row.entry is None:
            return [
                _error(
                    name,
                    "contract-row-entry",
                    f"the {label}'s row {name!r} has no region entered at a scene "
                    f"named {name!r}; name a row after its first region",
                )
            ]
    if _declaration(mine) != _declaration(theirs):
        return [
            _error(
                name,
                "contract-declaration-differs",
                f"region {name!r} is declared differently from the skeleton's "
                "(exits, reads or assume): a finished region keeps its stub's "
                "declaration -- change the skeleton first if the contract moved",
            )
        ]
    declared, planned = declared_regions(story), declared_regions(skeleton)
    findings: list[Finding] = []
    for entry in _entries(story, skeleton, mine, theirs):
        if entry != name and _member_declaration(declared[entry]) != (
            _member_declaration(planned[entry])
        ):
            findings.append(
                _error(
                    name,
                    "contract-declaration-differs",
                    f"region {entry!r} (row {name!r}) is declared differently "
                    "from the skeleton's (exits, reads or assume): a finished "
                    "region keeps its stub's declaration -- change the "
                    "skeleton first if the contract moved",
                )
            )
            continue
        findings += _compare_entry(story, skeleton, mine, theirs, entry, max_states)
    return findings


def _compare_entry(
    story: Story,
    skeleton: Story,
    mine: Row,
    theirs: Row,
    entry: str,
    max_states: int,
) -> list[Finding]:
    """The row's outcomes played from ``entry``, story against skeleton."""
    name = mine.name
    where = repr(name) if entry == name else f"{entry!r} (row {name!r})"
    arrivals = _arrivals(story, skeleton, mine, theirs, entry)
    if isinstance(arrivals, str):
        return [_error(name, "contract-unsummarized", f"region {where} {arrivals}")]
    keys = summary_keys(story, mine) | summary_keys(skeleton, theirs)
    sides = [
        _Side(story, mine, _once_bits(story, mine, entry)),
        _Side(skeleton, theirs, _once_bits(skeleton, theirs, entry)),
    ]
    for side in sides:
        try:
            for number_, arrival in enumerate(arrivals):
                found: set[Outcome] = set()
                for start in _starts(side, arrival, entry):
                    found |= summarize(side.story, side.row, start, keys, max_states)
                side.outcomes[number_] = found
        except SummaryUnfinished:
            whose = "its" if side.story is story else "the skeleton's"
            return [
                _error(
                    name,
                    "contract-unsummarized",
                    f"region {where}: {whose} summary could not be finished "
                    f"within {max_states} states (a loop that keeps changing a "
                    "key the story reads elsewhere?). The soft-lock proof is "
                    "unaffected.",
                )
            ]
    reads = _reads_at(story, mine, entry) | _reads_at(skeleton, theirs, entry)
    shown = frozenset(k for k in reads if k[0] != _VAR)
    extra: dict[Outcome, list[Arrival]] = {}
    missing: dict[Outcome, list[Arrival]] = {}
    for index, arrival in enumerate(arrivals):
        for outcome in sides[0].outcomes[index] - sides[1].outcomes[index]:
            extra.setdefault(outcome, []).append(arrival)
        for outcome in sides[1].outcomes[index] - sides[0].outcomes[index]:
            missing.setdefault(outcome, []).append(arrival)
    findings = [
        _error(
            name,
            "contract-extra-outcome",
            f"{_arriving(found, shown)}, region {where} can {outcome.text()}; the "
            "skeleton allows no such outcome",
        )
        for outcome, found in sorted(extra.items())
    ]
    findings += [
        _error(
            name,
            "contract-missing-outcome",
            f"{_arriving(found, shown)}, the skeleton promises that region "
            f"{where} can {outcome.text()}, but the story never does",
        )
        for outcome, found in sorted(missing.items())
    ]
    return findings


def _arriving(arrivals: Sequence[Arrival], keys: Iterable[Key]) -> str:
    first = arrivals[0].describe(keys)
    more = (
        f" (and {len(arrivals) - 1} more arrival states)" if len(arrivals) > 1 else ""
    )
    return f"arriving when {first}{more}" if first else f"on any arrival{more}"


def _error(row: str, code: str, message: str) -> Finding:
    return Finding(Severity.ERROR, message, code=code, scene=row)
