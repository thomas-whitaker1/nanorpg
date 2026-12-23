"""Witness files: known routes through a story, for ``--check --witness``.

A ``"check": "regions"`` story is not walked whole, so whether an ending can be
reached is proved by a route the real engine replays to it. The checker finds
most such routes itself; a witness file hands it the ones it cannot -- an
author's playthrough to each ending, say. It is versioned JSON::

    {
        "nanorpg_witnesses": 1,
        "routes": {"end_cloister": [0, 2, 1, 1, 0], "end_fever": [0, 1, 3]},
    }

Each route is the authored choice indices to take from the start scene, in
order -- exactly what the MCP ``play_path`` tool takes -- under a free-form
label (an ending's id reads well). A route is only ever a *claim*: ``--check``
replays it, credits everything it passes, and reports one the engine refuses
(``witness-broken``). A ``--record`` recording (``.nanopath``) is accepted as a
witness too, and a directory stands for every ``*.json`` and ``*.nanopath``
file in it. An opt-in plugin, like :mod:`.replay`: the CLI composes it; the
analysis takes plain routes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.replay import RECORD_SUFFIX, ReplayError, read_recording
from nanorpg.engine.shapes import ShapeChecker

__all__ = [
    "WITNESS_DIR",
    "WITNESS_FILE",
    "WITNESS_VERSION",
    "Witness",
    "WitnessError",
    "format_witnesses",
    "parse_witnesses",
    "read_witnesses",
    "story_witnesses",
]

#: Bumped if the witness file's shape ever changes.
WITNESS_VERSION: Final = 1

#: A witness file beside ``meta.json`` that a regions check uses unasked.
WITNESS_FILE: Final = "witnesses.json"

#: A directory of witness files beside ``meta.json``, used the same way.
WITNESS_DIR: Final = "witnesses"


class WitnessError(Exception):
    """A witness file could not be read as routes."""


_SHAPE: Final = ShapeChecker(WitnessError)


@dataclass(frozen=True)
class Witness:
    """One claimed route: a label, and the choice indices from the start."""

    label: str
    route: tuple[int, ...]


def parse_witnesses(data: Any, source: str = "witness file") -> list[Witness]:
    """The routes in a parsed witness file, validating its shape."""
    envelope = _SHAPE.ensure_dict(data, source)
    _SHAPE.ensure_version(envelope.get("nanorpg_witnesses"), WITNESS_VERSION, source)
    _SHAPE.check_keys(envelope, {"nanorpg_witnesses", "routes"}, source)
    routes = _SHAPE.ensure_dict(envelope.get("routes", {}), f"{source} 'routes'")
    found: list[Witness] = []
    for label, raw in routes.items():
        _SHAPE.check_printable(label, f"{source} route label")
        what = f"{source} route {label!r}"
        steps = _SHAPE.ensure_list(raw, what)
        route: list[int] = []
        for step in steps:
            if isinstance(step, bool) or not isinstance(step, int) or step < 0:
                raise WitnessError(
                    f"{what} must be a list of choice indices (whole numbers from 0 up)"
                )
            route.append(step)
        found.append(Witness(label, tuple(route)))
    return found


def _read_file(path: Path) -> list[Witness]:
    if path.suffix == RECORD_SUFFIX:
        try:
            recording = read_recording(path)
        except ReplayError as err:
            raise WitnessError(str(err)) from err
        return [Witness(path.stem, tuple(step.choice for step in recording.steps))]
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        raise WitnessError(f"no witness file at {path}") from err
    except (OSError, UnicodeDecodeError) as err:
        raise WitnessError(f"could not read {path}: {err}") from err
    try:
        data = json.loads(text, object_pairs_hook=_SHAPE.duplicate_key_hook(path.name))
    except (ValueError, RecursionError) as err:
        raise WitnessError(f"{path.name}: invalid JSON ({err})") from err
    return parse_witnesses(data, path.name)


def read_witnesses(path: Path) -> list[Witness]:
    """Every route in the file at ``path``, or in every witness file under it."""
    if path.is_dir():
        files = sorted(
            f
            for f in path.iterdir()
            if f.is_file() and f.suffix in (".json", RECORD_SUFFIX)
        )
        return [w for f in files for w in _read_file(f)]
    return _read_file(path)


def story_witnesses(story_dir: Path) -> list[Path]:
    """The story's own witness files: ``witnesses.json`` and ``witnesses/``
    beside its ``meta.json``, whichever exist."""
    if not story_dir.is_dir():
        return []
    found = [story_dir / WITNESS_FILE, story_dir / WITNESS_DIR]
    return [path for path in found if path.exists()]


def format_witnesses(routes: Mapping[str, Sequence[int]]) -> str:
    """``routes`` as a witness file's text, one route per line (diffable)."""
    lines = [
        f"  {json.dumps(label)}: {json.dumps(list(route), separators=(',', ':'))}"
        for label, route in routes.items()
    ]
    body = ",\n".join(lines)
    return f'{{"nanorpg_witnesses": {WITNESS_VERSION}, "routes": {{\n{body}\n}}}}\n'
