"""Save and load a :class:`GameState` as JSON.

The on-disk format captures the current scene, flags, inventory, vars, and the
set of consumed one-time choices, tagged with a ``version`` integer for forward
compatibility. It also records the story ``title`` and a ``saved_at`` timestamp
as descriptive metadata, so a load can tell the player what (and when) it
restored. Sets are stored as sorted lists so the state payload is deterministic.

Anything wrong with a save (missing file, corrupt JSON, wrong version, bad
shape) raises :class:`SaveError` with a human-readable message; the play loop
turns that into a notice rather than crashing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.shapes import ShapeChecker
from nanorpg.engine.state import GameState

__all__ = [
    "DEFAULT_SAVE_FILE",
    "SAVE_VERSION",
    "SaveError",
    "SavedGame",
    "load_game",
    "save_game",
]

SAVE_VERSION = 2
DEFAULT_SAVE_FILE = "nanorpg.nanosave"

#: Every field a save may carry; anything else is refused like content's typos.
_SAVE_KEYS: Final = {
    "version",
    "title",
    "saved_at",
    "scene",
    "flags",
    "inventory",
    "vars",
    "consumed",
}


class SaveError(Exception):
    """A save file could not be written or could not be read back as a game."""


#: Shape checks for a save file's JSON, reporting problems as a :class:`SaveError`
#: rather than a content error -- a bad save is the player's problem, not the
#: story author's.
_SAVE_SHAPE: Final = ShapeChecker(SaveError)


@dataclass(frozen=True)
class SavedGame:
    """A loaded save: the restored state plus its descriptive metadata.

    ``title`` and ``saved_at`` are informational (and may be ``None`` if absent);
    only ``state`` is needed to resume play.
    """

    state: GameState
    title: str | None
    saved_at: str | None


def _now_stamp() -> str:
    """A compact, human-readable UTC timestamp for the moment of saving."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")


def save_game(state: GameState, path: Path, *, title: str | None = None) -> None:
    """Write ``state`` to ``path`` as JSON, tagged with ``title`` and a timestamp."""
    data = {
        "version": SAVE_VERSION,
        "title": title,
        "saved_at": _now_stamp(),
        "scene": state.scene,
        "flags": sorted(state.flags),
        "inventory": list(state.inventory),
        "vars": dict(state.vars),
        "consumed": sorted(state.consumed),
    }
    try:
        # A var can still overflow to infinity in play (repeated huge ``inc``s);
        # json would write that as a bare ``Infinity`` this module then refuses
        # to read back, so it is refused on the way out instead.
        text = json.dumps(data, indent=2, allow_nan=False) + "\n"
    except ValueError as err:
        raise SaveError(
            "could not save: a var has overflowed past any finite number"
        ) from err
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as err:
        raise SaveError(f"could not write {path}: {err}") from err


def load_game(path: Path) -> SavedGame:
    """Read ``path`` and reconstruct the saved game (state plus metadata)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        raise SaveError(f"no save file at {path}") from err
    # UnicodeDecodeError is a ValueError, not an OSError, so it needs its own arm.
    except (OSError, UnicodeDecodeError) as err:
        raise SaveError(f"could not read {path}: {err}") from err

    try:
        # A hand-edited save with a repeated key would otherwise keep only the
        # last one, quietly restoring a state the file does not read as holding.
        data = json.loads(
            text, object_pairs_hook=_SAVE_SHAPE.duplicate_key_hook("save file")
        )
    # JSONDecodeError is a ValueError; deeply nested JSON raises RecursionError.
    except (ValueError, RecursionError) as err:
        raise SaveError(f"save file is not valid JSON ({err})") from err
    data = _SAVE_SHAPE.ensure_dict(data, "save file")

    # Version first: a newer save's new fields are a version problem.
    _SAVE_SHAPE.ensure_version(data.get("version"), SAVE_VERSION, "save")
    _SAVE_SHAPE.check_keys(data, _SAVE_KEYS, "save file")

    state = GameState(
        scene=_SAVE_SHAPE.ensure_str(data.get("scene"), _field("scene")),
        flags=set(_str_list(data, "flags")),
        # Inventory holds distinct items; a hand-edited duplicate is collapsed
        # rather than restored as a state play itself could never produce.
        inventory=list(dict.fromkeys(_str_list(data, "inventory"))),
        vars=_vars(data.get("vars", {})),
        consumed=set(_str_list(data, "consumed")),
    )
    return SavedGame(
        state=state,
        title=_optional_str(data.get("title"), _field("title")),
        saved_at=_optional_str(data.get("saved_at"), _field("saved_at")),
    )


def _field(key: str) -> str:
    """How a save field is named in an error message."""
    return f"save field {key!r}"


def _optional_str(value: Any, what: str) -> str | None:
    """Like ``ensure_str``, but an absent field is allowed (metadata only)."""
    return None if value is None else _SAVE_SHAPE.ensure_str(value, what)


def _str_list(data: dict[str, Any], key: str) -> tuple[str, ...]:
    return _SAVE_SHAPE.ensure_str_list(data.get(key, []), _field(key))


def _vars(raw: Any) -> dict[str, float]:
    value = _SAVE_SHAPE.ensure_dict(raw, _field("vars"))
    # JSON object keys are always strings, so their type needs no check -- but a
    # save file is as untrusted as a story, and a var name is quoted back in the
    # message below (and drawn by the status addon), so it must be printable.
    result: dict[str, float] = {}
    for name, number in value.items():
        _SAVE_SHAPE.check_printable(name, "save var name")
        result[name] = _SAVE_SHAPE.ensure_number(number, f"save var {name!r}")
    return result
