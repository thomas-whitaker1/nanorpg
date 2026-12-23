"""Witness files from the server: find them, save a route, repair the broken.

A ``regions`` story proves its endings reachable by *witnesses*: recorded
routes of choice indices from the start that the engine replays
(:mod:`nanorpg.engine.witness`). Several authors share one witness file, and
filling a skeleton's stub with a real venture changes how many steps a route
takes through it -- so every recorded route through that stub stops
replaying. An author working through the server cannot edit files, so the
server owns the file's upkeep:

- :func:`save_witness` replays a route and, only if the engine takes every
  step, stores it under its label.
- :func:`generate_witnesses` searches for routes to every scene and choice no
  route confirms yet (:func:`~nanorpg.engine.analysis.cover.cover`, seeded and
  repeatable) and adds them.
- :func:`repair_witnesses` re-routes each refused route through the regions it
  passes: back from the refusal to a region entry the route stood in, it tries
  every way through that region (played in the real engine) in place of the
  old steps there, and keeps a splice only if the rest of the route then
  replays to the same end (the scene its label names, or wherever it ended).
  A route it cannot repair is listed, never guessed at.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from nanorpg.engine.analysis.cover import cover
from nanorpg.engine.analysis.reach import replay
from nanorpg.engine.analysis.repair import repair_route
from nanorpg.engine.witness import (
    WITNESS_DIR,
    WITNESS_FILE,
    WitnessError,
    format_witnesses,
    read_witnesses,
    story_witnesses,
)
from nanorpg_mcp import stories
from nanorpg_mcp.results import ArgumentError, Result
from nanorpg_mcp.writing import write_text

__all__ = [
    "WITNESS_DIR",
    "WITNESS_FILE",
    "generate_witnesses",
    "repair_route",
    "repair_witnesses",
    "routes_in",
    "save_witness",
    "witness_paths",
]

#: The most unconfirmed targets an answer names (the rest are counted).
SHOWN_MISSING: Final = 20


def witness_paths(base: Path, paths: Sequence[Path] | None) -> list[Path]:
    """The witness files to use: those given, else the story's own, if any."""
    return list(paths) if paths is not None else story_witnesses(base)


def routes_in(paths: Sequence[Path]) -> list[tuple[str, tuple[int, ...]]]:
    """Every route in the witness files at ``paths``."""
    routes: list[tuple[str, tuple[int, ...]]] = []
    for path in paths:
        if not path.exists():
            raise ArgumentError(
                f"no witness file at {path}",
                [
                    "Pass the path of a witness file (or a directory of them), "
                    "or omit witnesses."
                ],
            )
        try:
            routes += [(w.label, w.route) for w in read_witnesses(path)]
        except WitnessError as err:
            raise ArgumentError(
                f"cannot read the witnesses at {path}: {err}",
                [
                    'A witness file is {"nanorpg_witnesses": 1, "routes": '
                    '{"<label>": [choice indices from the start]}}; fix it or '
                    "leave it out."
                ],
            ) from err
    return routes


def _file(root: Path, file: str | None) -> Path:
    """The witness file a tool writes: ``file`` (in the story), else the default."""
    name = file if file is not None else WITNESS_FILE
    if "/" in name or "\\" in name or not name.endswith(".json"):
        raise ArgumentError(
            f"witness file {name!r} must be a plain .json file name",
            [f"Omit file to use {WITNESS_FILE} beside meta.json."],
        )
    return root / name


def _write(path: Path, routes: dict[str, list[int]]) -> None:
    """Write ``routes`` as a witness file, one route per line (diffable)."""
    write_text(path, format_witnesses(routes))


def _story_root(root: Path) -> Path:
    if not (root / "meta.json").is_file():
        raise ArgumentError(
            f"{root} is not a story directory (no meta.json there)",
            ["Pass the story's directory."],
        )
    return root


def save_witness(
    root: Path, label: str, choices: Sequence[int], file: str | None
) -> Result:
    """Replay ``choices`` and, if the engine takes every one, save the route."""
    root = _story_root(root)
    story = stories.load(root)
    played = replay(story, choices)
    if played.blocked is not None:
        step, scene_id, index = played.blocked
        raise ArgumentError(
            f"the route is refused at step {step}: '{scene_id}' choice {index} is "
            "not offered there, so it was not saved",
            [
                f"Call play_path with choices={list(choices[:step])} to see what "
                f"'{scene_id}' offers there, fix the route, and save it again.",
                # An easy mistake: saving a from_region play's choices as they are.
                "A witness starts at the story's start: the choices of a "
                "play_path that began with from_scene or from_region are not "
                "one. Put play_path(to=<the scene it began in>)'s route_to in "
                "front of them.",
            ],
        )
    path = _file(root, file)
    routes = (
        {label: list(route) for label, route in routes_in([path])}
        if (path.exists())
        else {}
    )
    action = "replaced" if label in routes else "added"
    routes[label] = list(choices)
    _write(path, routes)
    return {
        "ok": True,
        "path": str(root),
        "file": str(path),
        "label": label,
        "action": action,
        "reaches": played.scene,
        "ending": played.ended,
        "steps": len(choices),
        "next_steps": [
            "check_story replays this file on every full or region check "
            "(witnesses beside meta.json are used unasked)."
        ],
    }


def repair_witnesses(root: Path, file: str | None, dry_run: bool = False) -> Result:
    """Repair every refused route in the story's witness file."""
    root = _story_root(root)
    story = stories.load(root)
    path = _file(root, file)
    if not path.exists():
        raise ArgumentError(
            f"no witness file at {path}",
            ["Save a route first with save_witness, or pass file."],
        )
    routes = {label: list(route) for label, route in routes_in([path])}
    repaired: dict[str, Result] = {}
    broken: dict[str, str] = {}
    for label, route in routes.items():
        played = replay(story, route)
        astray = label in story.scenes and played.scene != label
        if played.blocked is None and not astray:
            continue
        fixed = repair_route(story, route, label)
        if fixed is None:
            if played.blocked is not None:
                step, scene_id, index = played.blocked
                why = f"refused at step {step}: '{scene_id}' choice {index}"
            else:
                why = f"it now ends at '{played.scene}', not at '{label}'"
            broken[label] = (
                f"{why}; no way through the regions before it puts the rest of "
                "the route back on track"
            )
            continue
        repaired[label] = {"was": len(route), "now": len(fixed)}
        routes[label] = fixed
    if repaired and not dry_run:
        _write(path, routes)
    steps = []
    if broken:
        steps.append(
            "Each route under still_broken needs a new choice list: play it with "
            "play_path (to=<its label's scene> finds a route when it can) and "
            "save it with save_witness under the same label. If play_path says "
            "no route leads there, that scene is no longer reachable: the edit "
            "that broke the route cut it off (check_story names it), so fix "
            "the story, or save a route to wherever it should go instead."
        )
    steps.append("Run check_story to confirm the routes replay.")
    return {
        "ok": True,
        "path": str(root),
        "file": str(path),
        "saved": bool(repaired) and not dry_run,
        "routes": len(routes),
        "already_fine": len(routes) - len(repaired) - len(broken),
        "repaired": repaired,
        "still_broken": broken,
        "next_steps": steps,
    }


def _replaced(old: list[str], new: dict[str, tuple[int, ...]]) -> Result:
    """What a fresh search did to the routes that were in the file: how many
    it replaced, and the labels it found no route under again."""
    dropped = [label for label in old if label not in new]
    return {
        "replaced": len(old),
        "dropped": dropped[:SHOWN_MISSING],
        **(
            {"dropped_not_shown": len(dropped) - SHOWN_MISSING}
            if len(dropped) > SHOWN_MISSING
            else {}
        ),
    }


def generate_witnesses(
    root: Path,
    file: str | None,
    dry_run: bool = False,
    max_plays: int | None = None,
    fresh: bool = False,
) -> Result:
    """Search for routes to everything no witness confirms; add them to the file.

    ``fresh`` ignores the routes already in the file and replaces them all
    with what the search finds from nothing.
    """
    root = _story_root(root)
    story = stories.load(root)
    path = _file(root, file)
    routes = (
        {label: list(route) for label, route in routes_in([path])}
        if path.exists() and not fresh
        else {}
    )
    old = [label for label, _r in routes_in([path])] if fresh and path.exists() else []
    found = cover(
        story, witnesses=[(k, tuple(r)) for k, r in routes.items()], budget=max_plays
    )
    if (found.routes or old) and not dry_run:
        routes.update({label: list(route) for label, route in found.routes.items()})
        _write(path, routes)
    scenes = sum(1 for t in found.missing if isinstance(t, str))
    missing = [
        t if isinstance(t, str) else f"'{t[0]}' choice {t[1]}"
        for t in found.missing[:SHOWN_MISSING]
    ]
    steps = ["Run check_story with depth='full': it replays the witness file."]
    if found.exhausted:
        steps.insert(
            0,
            "The search spent max_plays before trying everything: call "
            "generate_witnesses again (it starts from the routes it saved) or "
            "with a larger max_plays.",
        )
    elif found.missing:
        steps.insert(
            0,
            "What is still unconfirmed may be unreachable (check_story proves "
            "that where it can), or only hard to find: play there with "
            "play_path and save the route with save_witness. Calling "
            "generate_witnesses again finds nothing more: it is repeatable.",
        )
    return {
        "ok": True,
        "path": str(root),
        "file": str(path),
        "saved": bool(found.routes or old) and not dry_run,
        **(_replaced(old, found.routes) if fresh else {}),
        "plays": found.plays,
        **({"search_stopped": "max_plays was spent"} if found.exhausted else {}),
        "added": len(found.routes),
        # Routes named after the ending they reach; the rest are cover_NNN.
        "endings_reached": sorted(k for k in found.routes if k in story.scenes),
        "routes": len(routes) + (len(found.routes) if dry_run else 0),
        "confirmed": {
            "scenes": len(found.scenes),
            "choices": len(found.choices),
        },
        "unconfirmed": {
            "scenes": scenes,
            "choices": len(found.missing) - scenes,
            "first": missing,
        },
        "next_steps": steps,
    }
