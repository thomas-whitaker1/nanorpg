"""Dense random small stories: every state feature, packed tight.

Where :mod:`.storygen` builds large, regular, chapter-shaped stories for
measuring, this builds tiny irregular ones for refereeing: a handful of scenes
with self-loops and back edges, flags and items in every condition slot,
counts naming a flag twice, rising, falling and ``set`` vars compared against
negative and fractional thresholds, one-time choices, and a random starting
state. Falling vars only fall on one-time choices (or rarely), so the exact
walk stays finite and can judge a folded one.

Every known-broken variant of the liveness fold is caught within 40 seeds of
this.
"""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

from nanorpg.engine.models import (
    Choice,
    Condition,
    CountCheck,
    Effect,
    InitialState,
    Scene,
    Story,
    VarCheck,
    VarOp,
)

__all__ = ["generate_dense"]

OPS = ("eq", "ne", "lt", "lte", "gt", "gte")


def generate_dense(seed: int, *, when: bool = False) -> Story:
    """A small random story packed with every state feature, seeded.

    ``when`` also gives choices a random ``when`` gate, drawn from a separate
    stream so the stories generated without it stay exactly as they were.
    """
    r = random.Random(seed)
    w = random.Random(seed + 7_919)
    n = r.randint(3, 7)
    ids = [f"s{i}" for i in range(n)]
    flags = [f"f{i}" for i in range(r.randint(0, 4))]
    items = [f"i{i}" for i in range(r.randint(0, 3))]
    # var kinds: rising (inc>=0 anywhere), falling (inc<=0), mixed (set/any)
    vars_ = [
        (f"v{i}", r.choice(("rising", "falling", "falling", "mixed")))
        for i in range(r.randint(0, 3))
    ]
    chain = r.random() < 0.5  # bias toward forward chains so bits actually die

    def cond() -> Condition | None:
        if r.random() < 0.35:
            return None
        kw: dict[str, Any] = {}
        if flags and r.random() < 0.4:
            kw["all_flags"] = tuple(r.sample(flags, r.randint(1, min(2, len(flags)))))
        if flags and r.random() < 0.25:
            kw["any_flags"] = tuple(r.sample(flags, r.randint(1, min(2, len(flags)))))
        if flags and r.random() < 0.3:
            kw["none_flags"] = tuple(r.sample(flags, 1))
        if items and r.random() < 0.3:
            kw["items"] = tuple(r.sample(items, 1))
        if vars_ and r.random() < 0.45:
            name, _ = r.choice(vars_)
            kw["var_checks"] = tuple(
                VarCheck(name, r.choice(OPS), r.choice((-2, -1, 0, 1, 2, 3, 1.5)))
                for _ in range(r.randint(1, 2))
            )
        if (flags or items) and r.random() < 0.25:
            cf = tuple(r.choices(flags, k=r.randint(0, 3))) if flags else ()
            ci = tuple(r.sample(items, r.randint(0, len(items)))) if items else ()
            if cf or ci:
                kw["count"] = CountCheck(cf, ci, ((r.choice(OPS), r.randint(0, 3)),))
        return Condition(**kw) if kw else None

    def effect(once: bool) -> Effect | None:
        if r.random() < 0.25:
            return None
        kw: dict[str, Any] = {}
        if flags and r.random() < 0.6:
            kw["set_flags"] = tuple(
                (r.choice(flags), r.random() < 0.6) for _ in range(r.randint(1, 3))
            )
        if items and r.random() < 0.4:
            kw["add_items"] = tuple(r.sample(items, r.randint(1, len(items))))
        if items and r.random() < 0.3:
            kw["remove_items"] = tuple(r.sample(items, 1))
        ops: list[VarOp] = []
        for name, kind in vars_:
            if r.random() > 0.4:
                continue
            if kind == "rising":
                ops.append(VarOp(name, "inc", r.choice((0, 1, 1, 2, 0.5))))
            elif kind == "falling":
                # unbounded falls only on one-time choices, so the exact walk
                # stays finite and can referee the floor fold
                if once or r.random() < 0.1:
                    ops.append(VarOp(name, "inc", r.choice((0, -1, -1, -2, -0.5))))
            else:
                if r.random() < 0.5:
                    ops.append(VarOp(name, "set", r.choice((-1, 0, 1, 2, 5))))
                if once and r.random() < 0.6:
                    ops.append(VarOp(name, "inc", r.choice((-2, -1, 1, 2))))
                if r.random() < 0.2:
                    ops.append(VarOp(name, "set", r.choice((0, 3))))
        if ops:
            kw["var_ops"] = tuple(ops)
        return Effect(**kw) if kw else None

    scenes: dict[str, Scene] = {}
    for k, sid in enumerate(ids):
        nch = 0 if (k == n - 1 or r.random() < 0.12) else r.randint(1, 4)
        chs = []
        for _ in range(nch):
            once = r.random() < 0.35
            if chain and r.random() < 0.75:
                goto = ids[min(n - 1, k + r.randint(0, 2))]
            else:
                goto = r.choice(ids)
            choice = Choice("c", goto, effect=effect(once), condition=cond(), once=once)
            if when and w.random() < 0.5:
                choice = replace(choice, when=cond())
            chs.append(choice)
        scenes[sid] = Scene(sid, "t", tuple(chs))
    initial = InitialState(
        flags=tuple(f for f in flags if r.random() < 0.3),
        items=tuple(i for i in items if r.random() < 0.3),
        vars=tuple(
            (name, r.choice((-3, 0, 1, 4, 10))) for name, _ in vars_ if r.random() < 0.5
        ),
    )
    return Story("fuzz", ids[0], scenes, {}, initial=initial)
