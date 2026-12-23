"""A large hub-and-venture story for the regions-mode scale test.

The shape of a long life-story at a royal court: eras of seasons, each era a hub
of ventures, each venture a region. Far too much state to walk
whole (a dozen bond meters, a year clock, a title group and a done-flag per
venture), but every hub is total on its own and every venture is a small
region, so ``regions`` mode proves it in time roughly linear in its size.

Per venture (a region entered from its era's hub, exiting back to it):

- the entry routes on the venture's bond meter: ``eq 0`` / ``eq 1`` /
  ``gte 2`` (a total router), each to a beat;
- a beat may call in a favour from the venture before it (a flag read on
  arrival), and always offers a plain way on;
- every beat raises the bond, so the climax, whose way home needs a bond of
  1 or more, is not total on its own but is within the region;
- the climax sets the venture's done flag, and offers a one-time boast.

The hub offers each venture inside a ``when`` window on the year clock and
only while it is not done, two one-time favours at court that warm every bond,
and a court the current title holds; a season passes (``lt 4``) or the era
ends (``gte 4``), which resets the clock. A title group (exactly one) is
changed at each era's end. Nothing in it is dead: every scene, choice and
both endings can be reached, which the witness search confirms.

Usage (from the repo root)::

    python -m benchmarks.kingdomgen OUT_DIR --eras 5 --ventures 50
    nanorpg --story OUT_DIR --check
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from nanorpg.engine.models import Group, InitialState, Scene, Story

__all__ = ["generate_kingdom", "kingdom_raw", "main"]

Raw = dict[str, Any]


def kingdom_raw(eras: int = 5, ventures: int = 50, bonds: int = 13) -> tuple[Raw, Raw]:
    """The story as raw JSON: ``(meta, scenes)``."""
    scenes: Raw = {}
    titles = [f"t_{e}" for e in range(eras + 1)]
    for e in range(eras):
        hub = f"e{e}_hub"
        nxt = f"e{e + 1}_hub" if e + 1 < eras else "epilogue"
        choices: list[Raw] = []
        for v in range(ventures):
            vid = f"e{e}_v{v}"
            window = v % 4
            choices.append(
                {
                    "label": f"Venture {v}",
                    "goto": vid,
                    "when": {"vars": {"yr": {"gte": window, "lte": window + 1}}},
                    "if": {"none": [f"{vid}_done"]},
                }
            )
            bond = f"b{v % bonds}"
            favour = f"e{e}_v{v - 4}_done" if v >= 4 else f"e{e}_start"
            entry: Raw = {
                "text": f"Venture {v} of era {e}.",
                "region": {
                    "exits": [hub],
                    "reads": {"vars": [bond], "flags": [favour]},
                },
                "choices": [
                    {
                        "label": "Cold",
                        "goto": f"{vid}_b0",
                        "if": {"vars": {bond: {"eq": 0}}},
                    },
                    {
                        "label": "Warm",
                        "goto": f"{vid}_b1",
                        "if": {"vars": {bond: {"eq": 1}}},
                    },
                    {
                        "label": "Close",
                        "goto": f"{vid}_b1",
                        "if": {"vars": {bond: {"gte": 2}}},
                    },
                ],
            }
            scenes[vid] = entry
            for beat in ("b0", "b1"):
                scenes[f"{vid}_{beat}"] = {
                    "text": "A beat.",
                    "choices": [
                        {
                            "label": "Call in a favour",
                            "goto": f"{vid}_end",
                            "if": {"all": [favour]},
                            "effect": {"vars": {bond: {"inc": 1}}},
                        },
                        {
                            "label": "Press on",
                            "goto": f"{vid}_end",
                            "effect": {"vars": {bond: {"inc": 1}}},
                        },
                    ],
                }
            scenes[f"{vid}_end"] = {
                "text": "The climax.",
                "choices": [
                    {
                        "label": "Boast",
                        "goto": hub,
                        "once": True,
                        "effect": {"flags": {f"{vid}_done": True}},
                    },
                    {
                        "label": "Go home",
                        "goto": hub,
                        "if": {"vars": {bond: {"gte": 1}}},
                        "effect": {"flags": {f"{vid}_done": True}},
                    },
                ],
            }
        promote = {t: t == titles[e + 1] for t in titles}
        choices.append({"label": "Hold court", "goto": hub, "if": {"all": [titles[e]]}})
        # Two favours at court per era, each warming every bond once.
        for n in range(2):
            choices.append(
                {
                    "label": f"Court favour {n}",
                    "goto": hub,
                    "once": True,
                    "effect": {"vars": {f"b{b}": {"inc": 1} for b in range(bonds)}},
                }
            )
        choices.append(
            {
                "label": "A season passes",
                "goto": hub,
                "if": {"vars": {"yr": {"lt": 4}}},
                "effect": {"vars": {"yr": {"inc": 1}}},
            }
        )
        choices.append(
            {
                "label": "The era ends",
                "goto": nxt,
                "if": {"vars": {"yr": {"gte": 4}}},
                "effect": {
                    "vars": {"yr": {"set": 0}},
                    "flags": {
                        **promote,
                        **({f"e{e + 1}_start": True} if e + 1 < eras else {}),
                    },
                },
            }
        )
        scenes[hub] = {"text": f"Era {e}.", "choices": choices}
    scenes["epilogue"] = {
        "text": "The end of the reign.",
        "choices": [
            {"label": "Rule on", "goto": "end_crowned", "if": {"all": [titles[-1]]}},
            {"label": "Abdicate", "goto": "end_abdicated"},
        ],
    }
    for name in ("crowned", "abdicated"):
        scenes[f"end_{name}"] = {"text": f"Ending: {name}."}
    meta: Raw = {
        "title": "Synthetic kingdom",
        "start": "e0_hub",
        "check": "regions",
        "initial": {"flags": [titles[0], "e0_start"]},
        "groups": {"title": {"flags": titles, "exactly_one": True}},
    }
    return meta, scenes


def generate_kingdom(eras: int = 5, ventures: int = 50, bonds: int = 13) -> Story:
    """The kingdom story, parsed through the real content models."""
    meta, raw = kingdom_raw(eras, ventures, bonds)
    groups = meta["groups"]["title"]
    return Story(
        title=meta["title"],
        start=meta["start"],
        scenes={sid: Scene.from_dict(sid, body) for sid, body in raw.items()},
        art={},
        initial=InitialState.from_dict(meta["initial"]),
        groups=(Group("title", tuple(groups["flags"]), (), True),),
        check="regions",
    )


def main(argv: list[str] | None = None) -> None:
    from nanorpg.engine.analysis import analyze_story

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, nargs="?", help="story directory to write")
    parser.add_argument("--eras", type=int, default=5)
    parser.add_argument("--ventures", type=int, default=50)
    parser.add_argument("--bonds", type=int, default=13)
    args = parser.parse_args(argv)
    if args.out is not None:
        meta, scenes = kingdom_raw(args.eras, args.ventures, args.bonds)
        (args.out / "scenes").mkdir(parents=True, exist_ok=True)
        (args.out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", "ascii")
        text = json.dumps(scenes, indent=2) + "\n"
        (args.out / "scenes" / "kingdom.json").write_text(text, "ascii")
    story = generate_kingdom(args.eras, args.ventures, args.bonds)
    began = time.perf_counter()
    report = analyze_story(story)
    took = time.perf_counter() - began
    print(
        f"{len(story.scenes)} scenes, {len(report.regions)} regions, "
        f"{sum(r.starts for r in report.regions)} arrival states, "
        f"{report.states_explored} states, {len(report.findings)} findings, "
        f"{took:.2f} s"
    )


if __name__ == "__main__":
    main()
