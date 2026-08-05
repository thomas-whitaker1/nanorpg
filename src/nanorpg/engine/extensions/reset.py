"""The ``reset`` command: start the story over from the beginning.

Reset just replaces the state with a fresh one; making the reset *undoable* is
the undo addon's concern (it snapshots before this command runs), so reset itself
stays history-agnostic.
"""

from __future__ import annotations

from nanorpg.engine.extensions.base import Command, CommandContext
from nanorpg.engine.state import GameState

__all__ = ["RESET"]


def _run(ctx: CommandContext) -> None:
    ctx.state = GameState(scene=ctx.story.start)
    ctx.notice = "You start over from the beginning."


RESET = Command(name="reset", aliases=frozenset({"reset", "restart"}), run=_run)
