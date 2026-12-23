"""Differential fuzzers for regions mode.

Two story families, both refereed against a brute-force walk of the real
engine *and* the whole walk:

- generate_uniform: small random graphs whose regions write assume
  over any key with every construct (all / any / none / items / count /
  vars), groups at-most-one and exactly-one over flags and items read in
  part, set and inc of both signs, when beside if, once,
  a non-trivial initial and overlapping, nesting regions;
- generate_venue: the hub-and-venue shape, where a region is
  entered in many states and does arithmetic and scratch writes before it
  gates -- the shape that catches an arrival enumeration that is too small.

scaled turns either into fractional numbers. referee returns every
way regions mode (or the whole walk) is unsound on a story; settle
drops broken groups and void regions first, so what remains is a story the
checker claims to prove.

Usage (from the repo root)::

    python -m benchmarks.fuzzgen [uniform|venue|scaled|scaled-venue] [first] [count]
"""

from __future__ import annotations

import copy
import random
import sys
from dataclasses import replace

from nanorpg.engine.analysis import analyze_story, walk_states
from nanorpg.engine.analysis.groups import group_broken
from nanorpg.engine.analysis.regions import live_at_entry, members, region_statics
from nanorpg.engine.models import (
    ContentError,
    InitialState,
    Scene,
    Story,
    parse_groups,
)
from nanorpg.engine.state import available_choices, commit_choice, start_state
from nanorpg.engine.validator import validate

__all__ = [
    "generate_uniform",
    "generate_venue",
    "referee",
    "scaled",
    "settle",
]

SOFT = ("region-softlock", "not-total", "not-total-undecided")
OPS = ("eq", "ne", "lt", "lte", "gt", "gte")


def _cond(rng, flags, items, names, p=1.0):
    c: dict = {}
    r = rng.random
    if flags and r() < 0.30 * p:
        c["all"] = rng.sample(flags, rng.randint(1, min(2, len(flags))))
    if flags and r() < 0.20 * p:
        c["any"] = rng.sample(flags, rng.randint(1, min(3, len(flags))))
    if flags and r() < 0.30 * p:
        c["none"] = rng.sample(flags, rng.randint(1, min(2, len(flags))))
    if items and r() < 0.20 * p:
        c["items"] = rng.sample(items, 1)
    if names and r() < 0.45 * p:
        v = rng.choice(names)
        ops = rng.sample(OPS, rng.choice((1, 1, 2)))
        c["vars"] = {v: {op: rng.randint(-1, 4) for op in ops}}
    if (flags or items) and r() < 0.15 * p:
        cnt: dict = {}
        if flags:
            cnt["flags"] = rng.sample(flags, rng.randint(1, len(flags)))
        if items and (r() < 0.5 or not flags):
            cnt["items"] = rng.sample(items, rng.randint(1, len(items)))
        if "flags" not in cnt and "items" not in cnt:
            cnt["flags"] = [flags[0]]
        n = len(cnt.get("flags", [])) + len(cnt.get("items", []))
        cnt[rng.choice(OPS)] = rng.randint(0, n)
        c["count"] = cnt
    return c


def _effect(rng, flags, items, names):
    e: dict = {}
    r = rng.random
    if flags and r() < 0.5:
        e["flags"] = {
            f: r() < 0.65 for f in rng.sample(flags, rng.randint(1, min(2, len(flags))))
        }
    if items and r() < 0.3:
        it: dict = {}
        if r() < 0.7:
            it["add"] = rng.sample(items, 1)
        if r() < 0.4:
            it["remove"] = rng.sample(items, 1)
        if it:
            e["items"] = it
    if names and r() < 0.5:
        v = rng.choice(names)
        roll = r()
        if roll < 0.55:
            e["vars"] = {v: {"inc": rng.choice((1, 1, 1, 2, -1, -1))}}
        elif roll < 0.85:
            e["vars"] = {v: {"set": rng.randint(-1, 4)}}
        elif roll < 0.93:
            e["vars"] = {v: {"set": rng.randint(0, 2), "inc": rng.choice((1, -1))}}
        else:
            e["vars"] = {v: {"inc": rng.choice((1, -1)), "set": rng.randint(0, 3)}}
    return e


def generate_uniform(seed: int) -> dict:
    rng = random.Random(seed)
    n = rng.randint(3, 6)
    ids = [f"s{i}" for i in range(n)]
    flags = ["a", "b", "c", "d", "e"][: rng.randint(1, 5)]
    items = ["p", "q"][: rng.randint(0, 2)]
    names = ["x", "y"][: rng.randint(0, 2)]
    # Sometimes forbid one direction so saturation folds apply.
    mono = {v: rng.choice(("up", "down", "both", "both")) for v in names}
    scenes: dict = {}
    for sid in ids:
        choices = []
        for _ in range(rng.randint(1, 4)):
            ch: dict = {"label": "go", "goto": rng.choice([*ids, *ids, "end"])}
            if rng.random() < 0.6:
                c = _cond(rng, flags, items, names)
                if c:
                    ch["if"] = c
            if rng.random() < 0.15:
                c = _cond(rng, flags, items, names)
                if c:
                    ch["when"] = c
            if rng.random() < 0.6:
                e = _effect(rng, flags, items, names)
                for v, ops in list(e.get("vars", {}).items()):
                    if "inc" in ops:
                        if mono[v] == "up":
                            ops["inc"] = abs(ops["inc"])
                        elif mono[v] == "down":
                            ops["inc"] = -abs(ops["inc"])
                    if "set" in ops and mono[v] == "up" and rng.random() < 0.7:
                        del ops["set"]
                    if not ops:
                        del e["vars"][v]
                if "vars" in e and not e["vars"]:
                    del e["vars"]
                if e:
                    ch["effect"] = e
            if rng.random() < 0.15:
                ch["once"] = True
            choices.append(ch)
        scenes[sid] = {"text": "t", "choices": choices}
    scenes["end"] = {"text": "e"}
    initial: dict = {}
    if rng.random() < 0.5:
        initial["flags"] = rng.sample(flags, rng.randint(0, min(2, len(flags))))
    if items and rng.random() < 0.3:
        initial["items"] = rng.sample(items, 1)
    if names and rng.random() < 0.5:
        initial["vars"] = {v: rng.randint(-1, 3) for v in names if rng.random() < 0.7}
    raw = {"start": "s0", "scenes": scenes, "initial": initial, "groups": {}}

    # A group, kept true by construction.
    pool = [("flag", f) for f in flags] + [("item", i) for i in items]
    if len(pool) >= 2 and rng.random() < 0.5:
        picked = rng.sample(pool, rng.randint(2, min(3, len(pool))))
        _add_group(raw, rng, picked, exactly_one=rng.random() < 0.35)

    # Regions.
    choosers = [s for s in ids if scenes[s]["choices"]]
    for entry in rng.sample(choosers, rng.randint(1, min(3, len(choosers)))):
        others = [s for s in [*ids, "end"] if s != entry]
        region: dict = {
            "exits": rng.sample(others, rng.randint(0, min(3, len(others))))
        }
        if rng.random() < 0.6:
            a = _cond(rng, flags, items, names, p=1.3)
            if a:
                region["assume"] = a
        scenes[entry]["region"] = region
    _guard_edges(raw, rng)
    return raw


def _add_group(raw, rng, picked, exactly_one):
    gflags = [n for k, n in picked if k == "flag"]
    gitems = [n for k, n in picked if k == "item"]
    grp: dict = {}
    if gflags:
        grp["flags"] = gflags
    if gitems:
        grp["items"] = gitems
    if exactly_one:
        grp["exactly_one"] = True
    raw["groups"] = {"g": grp}
    init = raw["initial"]
    held = [("flag", f) for f in init.get("flags", []) if f in gflags] + [
        ("item", i) for i in init.get("items", []) if i in gitems
    ]
    keep = held[:1]
    if exactly_one and not keep:
        keep = [rng.choice(picked)]
    init["flags"] = [f for f in init.get("flags", []) if f not in gflags] + [
        n for k, n in keep if k == "flag"
    ]
    init["items"] = [i for i in init.get("items", []) if i not in gitems] + [
        n for k, n in keep if k == "item"
    ]
    for scene in raw["scenes"].values():
        for ch in scene.get("choices", []):
            e = ch.get("effect")
            if not e:
                continue
            fl = e.get("flags", {})
            it = e.get("items", {})
            sets = [("flag", f) for f, on in fl.items() if on and f in gflags]
            adds = [
                ("item", i)
                for i in it.get("add", [])
                if i in gitems and i not in it.get("remove", [])
            ]
            winner = (sets + adds)[:1]
            # strip every write to members, then re-add a consistent one
            for f in gflags:
                fl.pop(f, None)
            if "add" in it:
                it["add"] = [i for i in it["add"] if i not in gitems]
            if "remove" in it:
                it["remove"] = [i for i in it["remove"] if i not in gitems]
            if winner:
                for f in gflags:
                    fl[f] = ("flag", f) == winner[0]
                if winner[0][0] == "item":
                    it.setdefault("add", []).append(winner[0][1])
                others = [i for i in gitems if ("item", i) != winner[0]]
                if others:
                    it.setdefault("remove", []).extend(others)
            if fl:
                e["flags"] = fl
            else:
                e.pop("flags", None)
            it = {k: v for k, v in it.items() if v}
            if it:
                e["items"] = it
            else:
                e.pop("items", None)
            if not e:
                del ch["effect"]


def _guard_edges(raw, rng):
    """Mostly make each way into an assuming region imply its assume."""
    scenes = raw["scenes"]
    for entry, scene in scenes.items():
        assume = scene.get("region", {}).get("assume")
        if not assume:
            continue
        for other in scenes.values():
            for ch in other.get("choices", []):
                if ch["goto"] != entry or rng.random() < 0.15:
                    continue
                gate = ch.setdefault("if", {})
                for k in ("all", "none", "items"):
                    if k in assume:
                        gate[k] = sorted({*gate.get(k, []), *assume[k]})
                for k in ("any", "count"):
                    if k in assume and k not in gate:
                        gate[k] = copy.deepcopy(assume[k])
                for v, ops in assume.get("vars", {}).items():
                    gate.setdefault("vars", {}).setdefault(v, {}).update(ops)
    # the start, too
    start_assume = scenes[raw["start"]].get("region", {}).get("assume")
    if start_assume and rng.random() < 0.7:
        init = raw["initial"]
        init["flags"] = sorted(
            ({*init.get("flags", [])} | {*start_assume.get("all", [])})
            - {*start_assume.get("none", [])}
        )


# --------------------------------------------------------------------------- #
# Building and refereeing
# --------------------------------------------------------------------------- #


def build(raw: dict) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw["scenes"].items()}
    st = Story(
        "T",
        raw["start"],
        scenes,
        {},
        initial=InitialState.from_dict(raw.get("initial") or {}),
        groups=parse_groups(raw.get("groups") or {}),
        check="regions",
    )
    validate(st)
    return st


def fill_reads(raw: dict) -> None:
    """Set every region's reads to what is live at its entry (well-formed)."""
    for scene in raw["scenes"].values():
        if "region" in scene:
            scene["region"].pop("reads", None)
    st = build(raw)
    for entry, scene in raw["scenes"].items():
        if "region" not in scene:
            continue
        live = live_at_entry(st, entry, members(st, entry))
        reads = {
            "flags": sorted(n for k, n in live.keys if k == "flag"),
            "items": sorted(n for k, n in live.keys if k == "item"),
            "vars": sorted(n for k, n in live.keys if k == "var"),
        }
        reads = {k: v for k, v in reads.items() if v}
        if reads:
            scene["region"]["reads"] = reads


def settle(raw: dict) -> Story | None:
    """Drop broken groups and void regions; None if the story will not build."""
    try:
        fill_reads(raw)
        st = build(raw)
    except ContentError:
        return None
    if group_broken(st):
        raw["groups"] = {}
        st = build(raw)
    changed = False
    for statics in region_statics(st):
        if statics.proof_void:
            del raw["scenes"][statics.entry]["region"]
            changed = True
    if changed:
        fill_reads(raw)
        st = build(raw)
    return st


def engine_walk(st: Story, cap: int = 4000):
    """(softlock scenes, reached scenes, offered (scene, i), complete?)."""
    first = start_state(st)

    def key(g):
        return (
            g.scene,
            frozenset(g.flags),
            frozenset(g.inventory),
            tuple(sorted((k, repr(v)) for k, v in g.vars.items() if v != 0)),
            frozenset(g.consumed),
        )

    seen = {key(first)}
    todo = [first]
    locks, reached, offered_pairs = set(), set(), set()
    at = 0
    while at < len(todo):
        g = todo[at]
        at += 1
        scene = st.scenes[g.scene]
        reached.add(scene.id)
        offered = available_choices(scene, g)
        if scene.choices and not offered:
            locks.add(scene.id)
        for index, choice in offered:
            offered_pairs.add((scene.id, index))
            n = copy.deepcopy(g)
            commit_choice(scene, index, n)
            n.scene = choice.goto
            k = key(n)
            if k not in seen:
                if len(seen) >= cap:
                    return locks, reached, offered_pairs, False
                seen.add(k)
                todo.append(n)
    return locks, reached, offered_pairs, True


def referee(raw: dict, max_states: int = 30_000) -> list[str]:
    """Every way regions mode (or the whole walk) is unsound on this story."""
    st = settle(raw)
    if st is None:
        return []
    whole = walk_states(replace(st, check="whole"), max_states=max_states)
    e_locks, e_reached, e_offered, complete = engine_walk(st)
    problems: list[str] = []
    w_locks = {s for s in whole.dead_ends if st.scenes[s].choices}
    if not whole.truncated:
        if not e_locks <= w_locks:
            problems.append(f"WHOLE walk missed engine soft-locks {e_locks - w_locks}")
        if complete and w_locks != e_locks:
            problems.append(f"WHOLE walk invents soft-locks {w_locks - e_locks}")
        if complete and whole.reachable != e_reached:
            problems.append("WHOLE walk reachable differs from the engine")
        if complete and whole.selectable != e_offered:
            problems.append("WHOLE walk selectable differs from the engine")
    truth = e_locks if (whole.truncated or complete) else w_locks | e_locks
    if whole.truncated and not complete:
        truth = e_locks  # partial truth: still, every one of these is real
    rep = analyze_story(st, max_states=max_states)
    if any(not r.proven for r in rep.regions):
        return problems
    if any(f.severity.name == "ERROR" for f in rep.findings):
        return problems
    flagged = {f.scene for f in rep.findings if f.code in SOFT}
    for scene in sorted(truth - flagged):
        problems.append(f"REGIONS missed the soft-lock at {scene}")
    reach = e_reached
    for f in rep.findings:
        if f.code == "ghost-scene" and f.scene in reach:
            problems.append(f"REGIONS call {f.scene} dead, but play reaches it")
        if f.code == "dead-choice" and (f.scene, f.choice) in e_offered:
            problems.append(f"REGIONS call {f.scene} choice {f.choice} dead")
    reach = rep.reach
    if complete and reach is not None:
        for scene in sorted(reach.scenes - e_reached):
            problems.append(f"REGIONS confirm {scene}, which play never reaches")
        for pair in sorted(reach.choices - e_offered):
            problems.append(f"REGIONS confirm {pair}, which play never offers")
    return problems


def _var_gate(rng, v):
    ops = rng.sample(OPS, rng.choice((1, 1, 2)))
    return {"vars": {v: {op: rng.randint(0, 4) for op in ops}}}


def generate_venue(seed: int) -> dict:
    rng = random.Random(seed)
    flags = ["a", "b", "c", "d"][: rng.randint(1, 4)]
    items = ["p", "q"][: rng.randint(0, 2)]
    names = ["x", "y"][: rng.randint(1, 2)]
    sign = {v: rng.choice(("up", "up", "down", "both")) for v in names}

    def inc(v):
        d = rng.choice((1, 1, 2))
        if sign[v] == "down" or (sign[v] == "both" and rng.random() < 0.4):
            d = -d
        return d

    scenes: dict = {"end": {"text": "e"}}
    hub: list = []
    # Hub loops: change state, some once, some gated (so vars stay bounded).
    for _ in range(rng.randint(1, 4)):
        ch: dict = {"label": "go", "goto": "hub"}
        roll = rng.random()
        if roll < 0.45:
            v = rng.choice(names)
            ch["effect"] = {"vars": {v: {"inc": inc(v)}}}
            if rng.random() < 0.6:
                op = "lt" if ch["effect"]["vars"][v]["inc"] > 0 else "gt"
                ch["if"] = {"vars": {v: {op: rng.randint(0, 4)}}}
        elif roll < 0.6 and sign[rng.choice(names)] != "up":
            v = rng.choice(names)
            ch["effect"] = {"vars": {v: {"set": rng.randint(0, 4)}}}
        else:
            e = _effect(rng, flags, items, [])
            if e:
                ch["effect"] = e
        if rng.random() < 0.2:
            ch["once"] = True
        hub.append(ch)
    hub.append({"label": "go", "goto": "end"})
    scenes["hub"] = {"text": "h", "choices": hub}

    for k in range(rng.randint(1, 3)):
        chain = [f"v{k}_{j}" for j in range(rng.randint(1, 4))]
        for j, sid in enumerate(chain):
            choices = []
            for _ in range(rng.randint(1, 3)):
                roll = rng.random()
                if j + 1 < len(chain) and roll < 0.6:
                    goto = chain[j + 1]
                elif roll < 0.75:
                    goto = rng.choice(chain)
                else:
                    goto = "hub"
                ch = {"label": "go", "goto": goto}
                if rng.random() < 0.55:
                    v = rng.choice(names)
                    r2 = rng.random()
                    if r2 < 0.6:
                        ch["effect"] = {"vars": {v: {"inc": inc(v)}}}
                    elif r2 < 0.8 and sign[v] != "up":
                        ch["effect"] = {"vars": {v: {"set": rng.randint(0, 3)}}}
                    else:
                        e = _effect(rng, flags, items, [])
                        if e:
                            ch["effect"] = e
                # entry scenes gate less, so a var is often inc'ed before read
                if rng.random() < (0.25 if j == 0 else 0.7):
                    c = (
                        _var_gate(rng, rng.choice(names))
                        if rng.random() < 0.6
                        else _cond(rng, flags, items, names)
                    )
                    if c:
                        ch["if"] = c
                if rng.random() < 0.1:
                    c = _cond(rng, flags, items, names)
                    if c:
                        ch["when"] = c
                if rng.random() < 0.15:
                    ch["once"] = True
                choices.append(ch)
            scenes[sid] = {"text": "t", "choices": choices}
        region: dict = {"exits": ["hub"]}
        if rng.random() < 0.7:
            a: dict = {}
            for v in names:
                if rng.random() < 0.6:
                    lo = rng.randint(0, 2)
                    a.setdefault("vars", {})[v] = {
                        "gte": lo,
                        "lte": lo + rng.randint(0, 4),
                    }
            if rng.random() < 0.4:
                a.update(_cond(rng, flags, items, [], p=1.2))
            if a:
                region["assume"] = a
        scenes[chain[0]]["region"] = region
        enter: dict = {"label": "go", "goto": chain[0]}
        if rng.random() < 0.4:
            c = _cond(rng, flags, items, names)
            if c:
                enter["if"] = c
        hub.insert(rng.randint(0, len(hub) - 1), enter)
        # sometimes a nested region on an inner scene, leaving to the next
        if len(chain) >= 3 and rng.random() < 0.3:
            scenes[chain[1]]["region"] = {"exits": [chain[2], "hub"]}

    initial: dict = {}
    if rng.random() < 0.5:
        initial["flags"] = rng.sample(flags, rng.randint(0, min(2, len(flags))))
    if items and rng.random() < 0.3:
        initial["items"] = rng.sample(items, 1)
    if rng.random() < 0.5:
        initial["vars"] = {v: rng.randint(0, 3) for v in names if rng.random() < 0.7}
    raw = {"start": "hub", "scenes": scenes, "initial": initial, "groups": {}}
    pool = [("flag", f) for f in flags] + [("item", i) for i in items]
    if len(pool) >= 2 and rng.random() < 0.5:
        picked = rng.sample(pool, rng.randint(2, min(3, len(pool))))
        _add_group(raw, rng, picked, exactly_one=rng.random() < 0.35)
    _guard_edges(raw, rng)
    return raw


def _scale(raw: dict, seed: int) -> dict:
    rng = random.Random(seed * 7919 + 1)
    factor = {v: rng.choice((0.5, 0.5, 0.25, 1, 1.5)) for v in ("x", "y")}

    def cond(c):
        for v, ops in (c or {}).get("vars", {}).items():
            for op in ops:
                ops[op] = ops[op] * factor[v]

    for scene in raw["scenes"].values():
        if "region" in scene:
            cond(scene["region"].get("assume"))
        for ch in scene.get("choices", []):
            cond(ch.get("if"))
            cond(ch.get("when"))
            for v, ops in ch.get("effect", {}).get("vars", {}).items():
                for op in ops:
                    # keep some incs whole so a var can be whole-stepped but
                    # fraction-gated
                    if op == "set" or rng.random() < 0.6:
                        ops[op] = ops[op] * factor[v]
    for v in list(raw.get("initial", {}).get("vars", {})):
        raw["initial"]["vars"][v] *= factor[v]
    return raw


def scaled(generate):
    """generate, with its var numbers made fractional."""

    def make(seed: int) -> dict:
        return _scale(generate(seed), seed)

    return make


FAMILIES = {
    "uniform": generate_uniform,
    "venue": generate_venue,
    "scaled": scaled(generate_uniform),
    "scaled-venue": scaled(generate_venue),
}


def main() -> None:
    args = sys.argv[1:]
    family = args[0] if args else "uniform"
    first = int(args[1]) if len(args) > 1 else 0
    count = int(args[2]) if len(args) > 2 else 500
    make = FAMILIES[family]
    problems = stories = regions = 0
    for seed in range(first, first + count):
        raw = make(seed)
        found = referee(copy.deepcopy(raw))
        st = settle(copy.deepcopy(raw))
        if st is not None:
            stories += 1
            regions += sum(s.region is not None for s in st.scenes.values())
        for p in found:
            problems += 1
            print(f"seed {seed}: {p}")
    print(f"{family}: {stories} stories, {regions} regions, {problems} problems")


if __name__ == "__main__":
    main()
