"""The ``reset`` command: start the story over from the beginning.

Reset just replaces the state with a fresh one (the story's declared initial
state, as a new game has); making the reset *undoable* is
the undo addon's concern (it snapshots before this command runs), so reset itself
stays history-agnostic.
"""

from __future__ import annotations

from nanorpg.engine.extensions.base import Command, CommandContext
from nanorpg.engine.state import start_state

__all__ = ["RESET"]


def _run(ctx: CommandContext) -> None:
    ctx.state = start_state(ctx.story)
    ctx.notice = "You start over from the beginning."


RESET = Command(name="reset", aliases=frozenset({"reset", "restart"}), run=_run)
