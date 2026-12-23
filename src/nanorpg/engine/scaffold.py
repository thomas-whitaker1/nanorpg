"""Write a new, ready-to-play story directory: the ``--new`` scaffold.

Starting a story means getting three things right at once -- ``meta.json``'s
shape, a scene map keyed by id, and a graph whose links all resolve -- before
``--validate`` will say anything useful at all. This module writes a story that
already passes ``validate`` and ``analyze_story`` with nothing to report, so an
author begins by editing working prose rather than by assembling a skeleton.

Like :mod:`nanorpg.engine.bundle` and :mod:`nanorpg.engine.graph`, this is an
opt-in *plugin*: the CLI composes it behind ``--new`` and the loader and play
loop never import it. Nothing here runs at play time.

The template is a literal here rather than a story directory shipped under
``content/``, because :func:`nanorpg.engine.loader.discover_stories` treats any
child of that directory holding a ``meta.json`` as a bundled story -- a template
living there would appear in ``--list`` and in the launcher menu. That is not
story-specific *logic*: the engine reads this story exactly as it reads any
other, and the scaffold's soundness is proved by loading what it writes
(``tests/test_scaffold.py``) rather than asserted by inspection.
"""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.models import ContentError

__all__ = ["SCAFFOLD_DIRS", "SCAFFOLD_FILES", "write_scaffold"]


def _json_text(data: Any) -> str:
    """Render ``data`` as the indented JSON a story file is written in."""
    return json.dumps(data, indent=2) + "\n"


# --------------------------------------------------------------------------- #
# The template. Small on purpose, but not the barest possible graph: it carries
# one effect, one `once`, and one gated choice, so an author has a worked
# example of each in front of them. It is the same starter story the README
# prints under "A complete minimal story".
# --------------------------------------------------------------------------- #

_META: Final[dict[str, Any]] = {"title": "The Lantern", "start": "porch"}

_STORY: Final[dict[str, Any]] = {
    "porch": {
        "text": (
            "A dark porch. A lantern hangs by the door, and stairs lead "
            "down into a cellar."
        ),
        "choices": [
            {
                "label": "Take the lantern.",
                "goto": "porch",
                "effect": {"items": {"add": ["lantern"]}},
                "once": True,
            },
            {
                "label": "Go down to the cellar.",
                "goto": "cellar",
                "if": {"items": ["lantern"]},
            },
            {"label": "Turn back and go home.", "goto": "home"},
        ],
    },
    "cellar": {
        "text": (
            "The lantern lights a cozy, forgotten room. You rest here a while. The end."
        )
    },
    "home": {"text": "You head home under the stars. The end."},
}

#: Directories the scaffold creates, in creation order. ``art/`` is written
#: empty -- a story needs no art -- so that the layout an author sees is the
#: whole convention, with the place a ``<id>.txt`` goes already marked out.
SCAFFOLD_DIRS: Final = ("scenes", "art")

#: The files the scaffold writes, as (relative path, contents) in write order.
SCAFFOLD_FILES: Final = (
    ("meta.json", _json_text(_META)),
    ("scenes/story.json", _json_text(_STORY)),
)


# --------------------------------------------------------------------------- #
# Writing it out
# --------------------------------------------------------------------------- #


def _create_dir(target: Path, created: list[Path]) -> None:
    """Create ``target`` and any missing parents, recording each one made.

    Parents are walked explicitly rather than left to ``mkdir(parents=True)``
    so that every directory this call brings into being is in ``created``, and
    a rollback therefore removes all of them.
    """
    if target.is_dir():
        return
    if target.parent == target:
        # A filesystem root that is not a directory: a drive that does not
        # exist. Recursing further would never terminate.
        raise OSError(f"{target} does not exist")
    _create_dir(target.parent, created)
    target.mkdir()
    created.append(target)


def _undo(created: list[Path]) -> None:
    """Remove what this run created, newest first.

    Cleanup runs with an error already in flight, so a removal that itself
    fails is suppressed: the original problem is the one worth reporting.
    """
    for target in reversed(created):
        with suppress(OSError):
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()


def write_scaffold(path: Path) -> None:
    """Write a new story directory at ``path``.

    Refuses a target that already holds anything but an ``art/`` folder (art
    drawn before the story is written is kept), and leaves nothing behind if
    a write fails partway through: every path created is removed again, so a
    second attempt sees a clean slate rather than half a story.
    """
    if path.exists() and not path.is_dir():
        raise ContentError(f"refusing to write a new story over a file: {path}")
    if path.is_dir() and any(
        entry.name != "art" or not entry.is_dir() for entry in path.iterdir()
    ):
        raise ContentError(
            f"refusing to write a new story into a non-empty directory: {path} "
            "(only an art/ folder may be there already)"
        )

    created: list[Path] = []
    try:
        _create_dir(path, created)
        for name in SCAFFOLD_DIRS:
            _create_dir(path / name, created)
        for relative, text in SCAFFOLD_FILES:
            target = path.joinpath(*relative.split("/"))
            target.write_text(text, encoding="utf-8")
            created.append(target)
    # ValueError: a path no filesystem accepts, such as one holding a NUL byte.
    except (OSError, ValueError) as err:
        _undo(created)
        raise ContentError(f"could not create a new story at {path}: {err}") from err
