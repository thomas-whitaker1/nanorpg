"""Generate large synthetic stories shaped like a deep-state flagship.

The shape is a chain of chapters. Each chapter is a *hub* scene that fans out to
``sides`` side scenes (each returning to the hub, so the hub is a loop), and a
*seam* scene that closes the chapter: it clears the chapter's local flags and
items, may write a persistent "memory" flag that later chapters read, and moves
on to the next hub. The last seam leads to a finale with gated endings.

Every knob in :class:`Knobs` turns on one feature the analysis walk must handle:

``flags``    chapter-local flags set by side scenes and read by hub/side gates
``memory``   persistent flags written at each seam and read in later chapters
``rising``   vars that only ever increase (folded by the walk's ceiling)
``falling``  vars that go down too (``inc`` -1 behind a ``gte 1`` gate, ``set``)
``once``     a chain of one-time choices per chapter, each gated on the last
``counts``   ``count``-gated hub choices over the chapter's flags and items
``items``    chapter items granted by trades and removed at the seam
``wander``   side scenes also link to their neighbour (loops besides the hub)
``clear``    fraction of chapter flags the seam clears (1.0 = all of them)

Generation is deterministic for a given :class:`Knobs` (``seed`` drives every
random gate), and every state space it produces is finite: rising vars saturate
under the walk's fold, falling vars are only earned by one-time choices, and
spending is gated at ``gte 1``.

Usage (from the repo root)::

    python -m benchmarks.storygen OUT_DIR --chapters 6 --sides 8 --flags 4
    nanorpg --story OUT_DIR --check
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from nanorpg.engine.models import Scene, Story

__all__ = [
    "Knobs",
    "add_knob_arguments",
    "generate",
    "generate_raw",
    "knobs_from",
    "main",
    "write_story",
]


@dataclass(frozen=True)
class Knobs:
    """The size and feature mix of a generated story (see the module docstring)."""

    seed: int = 0
    chapters: int = 3
    sides: int = 5
    flags: int = 3
    memory: int = 1
    rising: int = 2
    falling: int = 1
    once: int = 2
    counts: int = 1
    items: int = 1
    wander: bool = True
    clear: float = 1.0

    @property
    def scene_count(self) -> int:
        """Scenes the story will have: hubs, sides, seams, finale, 3 endings."""
        return self.chapters * (self.sides + 2) + 4


Raw = dict[str, Any]


def _hub(c: int) -> str:
    return f"c{c}_hub"


def _side(c: int, j: int) -> str:
    return f"c{c}_s{j}"


def _seam(c: int) -> str:
    return f"c{c}_seam"


def generate_raw(knobs: Knobs) -> tuple[Raw, Raw]:
    """The story as raw JSON: ``(meta, scenes)``, ready to write or parse."""
    rng = random.Random(knobs.seed)
    k = knobs
    rising = [f"r{i}" for i in range(k.rising)]
    falling = [f"g{i}" for i in range(k.falling)]
    memories: list[str] = []
    scenes: Raw = {}

    for c in range(k.chapters):
        flags = [f"c{c}_f{i}" for i in range(k.flags)]
        items = [f"c{c}_i{i}" for i in range(k.items)]
        nxt = _hub(c + 1) if c + 1 < k.chapters else "finale"

        def gate(flags: list[str] = flags) -> Raw | None:
            """A random gate over what this chapter can see, or none."""
            roll = rng.random()
            if roll < 0.55:
                return None
            if roll < 0.7 and flags:
                return {"all": [rng.choice(flags)]}
            if roll < 0.8 and flags:
                return {"none": [rng.choice(flags)]}
            if roll < 0.9 and rising:
                return {"vars": {rng.choice(rising): {"gte": rng.randint(1, 4)}}}
            if memories:
                return {"any": rng.sample(memories, min(2, len(memories)))}
            return None

        # The hub: a door to every side scene, count gates, and the way on.
        hub_choices: list[Raw] = []
        for j in range(k.sides):
            choice: Raw = {"label": f"Visit {j}", "goto": _side(c, j)}
            if j > 0 and (cond := gate()) is not None:
                choice["if"] = cond
            hub_choices.append(choice)
        counted = flags + items
        for n in range(k.counts if counted else 0):
            hub_choices.append(
                {
                    "label": f"Council {n}",
                    "goto": _seam(c),
                    "if": {
                        "count": {
                            "flags": flags,
                            "items": items,
                            "gte": rng.randint(2, max(2, len(counted))),
                        }
                    },
                    "effect": {"vars": {rising[0]: {"inc": 1}}} if rising else {},
                }
            )
        advance: Raw = {"label": "Move on", "goto": _seam(c)}
        if flags:
            advance["if"] = {"count": {"flags": flags, "gte": 1}}
        hub_choices.append(advance)
        scenes[_hub(c)] = {"text": f"Chapter {c} hub.", "choices": hub_choices}

        # Side scenes: act (sets a flag, raises a var), trade, wander, leave.
        for j in range(k.sides):
            choices: list[Raw] = []
            act_effect: Raw = {}
            if flags:
                act_effect["flags"] = {flags[j % len(flags)]: True}
            if rising:
                act_effect["vars"] = {rising[j % len(rising)]: {"inc": 1}}
            act: Raw = {"label": "Act", "goto": _hub(c), "effect": act_effect}
            if j < k.once:
                act["once"] = True
                if j > 0 and flags:
                    act["if"] = {"all": [flags[(j - 1) % len(flags)]]}
            choices.append(act)
            if falling:
                g = falling[j % len(falling)]
                if j % 5 == 4:
                    choices.append(
                        {
                            "label": "Reset",
                            "goto": _hub(c),
                            "effect": {"vars": {g: {"set": 0}}},
                        }
                    )
                elif j % 2 == 0:
                    choices.append(
                        {
                            "label": "Earn",
                            "goto": _hub(c),
                            "once": True,
                            "effect": {"vars": {g: {"inc": 1}}},
                        }
                    )
                else:
                    spend: Raw = {"vars": {g: {"inc": -1}}}
                    if items:
                        spend["items"] = {"add": [items[j % len(items)]]}
                    choices.append(
                        {
                            "label": "Spend",
                            "goto": _hub(c),
                            "if": {"vars": {g: {"gte": 1}}},
                            "effect": spend,
                        }
                    )
            if k.wander and k.sides > 1:
                wander: Raw = {"label": "Wander", "goto": _side(c, (j + 1) % k.sides)}
                if (cond := gate()) is not None:
                    wander["if"] = cond
                choices.append(wander)
            if memories and rng.random() < 0.5:
                choices.append(
                    {
                        "label": "Remember",
                        "goto": _hub(c),
                        "if": {"all": [rng.choice(memories)]},
                        "effect": {"vars": {rising[0]: {"inc": 1}}} if rising else {},
                    }
                )
            choices.append({"label": "Leave", "goto": _hub(c)})
            scenes[_side(c, j)] = {
                "text": f"Side {j} of chapter {c}.",
                "choices": choices,
            }

        # The seam: clear the chapter's local state, maybe write a memory.
        cleared = flags[: round(k.clear * len(flags))]
        close: Raw = {}
        if cleared:
            close["flags"] = dict.fromkeys(cleared, False)
        if items:
            close["items"] = {"remove": items}
        seam_choices: list[Raw] = []
        written: list[str] = []
        for m in range(k.memory if flags else 0):
            memory = f"m{c}_{m}"
            effect = json.loads(json.dumps(close))
            effect.setdefault("flags", {})[memory] = True
            seam_choices.append(
                {
                    "label": f"Remember {m}",
                    "goto": nxt,
                    "if": {"all": [flags[m % len(flags)]]},
                    "effect": effect,
                }
            )
            written.append(memory)
        plain: Raw = {"label": "Go on", "goto": nxt}
        if close:
            plain["effect"] = close
        seam_choices.append(plain)
        scenes[_seam(c)] = {"text": f"Chapter {c} ends.", "choices": seam_choices}
        memories.extend(written)

    finale: list[Raw] = []
    if memories:
        finale.append(
            {"label": "Triumph", "goto": "end_good", "if": {"all": memories[:2]}}
        )
    if rising:
        finale.append(
            {
                "label": "Muddle",
                "goto": "end_mixed",
                "if": {"vars": {rising[-1]: {"gte": 2}}},
            }
        )
    finale.append({"label": "Fade", "goto": "end_plain"})
    scenes["finale"] = {"text": "The finale.", "choices": finale}
    for end in ("end_good", "end_mixed", "end_plain"):
        scenes[end] = {"text": f"The end ({end})."}

    meta: Raw = {"title": f"Synthetic {k.scene_count}", "start": _hub(0)}
    return meta, scenes


def generate(knobs: Knobs) -> Story:
    """The story for ``knobs``, parsed through the real content models."""
    meta, raw = generate_raw(knobs)
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(title=meta["title"], start=meta["start"], scenes=scenes, art={})


def write_story(knobs: Knobs, out: Path) -> None:
    """Write the story for ``knobs`` as a story directory at ``out``."""
    meta, scenes = generate_raw(knobs)
    (out / "scenes").mkdir(parents=True, exist_ok=True)
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", "ascii")
    text = json.dumps(scenes, indent=2) + "\n"
    (out / "scenes" / "generated.json").write_text(text, "ascii")


def add_knob_arguments(parser: argparse.ArgumentParser) -> None:
    """One ``--name`` option per :class:`Knobs` field, defaulting to its default."""
    for f in fields(Knobs):
        default = f.default
        if isinstance(default, bool):
            parser.add_argument(
                f"--{f.name}", action=argparse.BooleanOptionalAction, default=default
            )
        else:
            parser.add_argument(f"--{f.name}", type=type(default), default=default)


def knobs_from(args: argparse.Namespace) -> Knobs:
    """The :class:`Knobs` an argument namespace built by ``add_knob_arguments``
    describes."""
    return Knobs(**{f.name: getattr(args, f.name) for f in fields(Knobs)})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="story directory to write")
    add_knob_arguments(parser)
    args = parser.parse_args(argv)
    knobs = knobs_from(args)
    write_story(knobs, args.out)
    print(f"wrote {knobs.scene_count} scenes to {args.out}")


if __name__ == "__main__":
    main()
