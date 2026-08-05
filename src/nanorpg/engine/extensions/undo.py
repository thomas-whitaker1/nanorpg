"""The undo addon: history snapshots plus the ``back`` command.

This is the first addon, and the reference example of the pattern: a single,
cohesive feature that owns its state (the history stack), observes the loop to
keep that state current, and contributes the command that consumes it. Enabling
or disabling undo is therefore one switch -- with it off, the loop never
snapshots and ``back`` is simply not offered.

The addon knows about a couple of specific built-in commands (it makes ``reset``
undoable and clears history after a ``load``); that is the addon's domain
knowledge, and the core loop remains unaware of any of it.
"""

from __future__ import annotations

from copy import deepcopy

from nanorpg.engine.extensions.addons import Addon
from nanorpg.engine.extensions.base import Command, CommandContext
from nanorpg.engine.extensions.reset import RESET
from nanorpg.engine.extensions.save_load import LOAD
from nanorpg.engine.state import GameState

__all__ = ["UndoAddon"]


class UndoAddon(Addon):
    """Records state before each step so the player can ``back`` out of it."""

    def __init__(self) -> None:
        self._history: list[GameState] = []
        # `back` closes over this instance's history, so it pops the right stack.
        self.commands = (
            Command(name="back", aliases=frozenset({"back", "undo"}), run=self._back),
        )

    def before_transition(self, state: GameState) -> None:
        self._snapshot(state)

    def before_command(self, command: Command, state: GameState) -> None:
        # Snapshot before a reset so the player can `back` out of starting over.
        if command is RESET:
            self._snapshot(state)

    def after_command(self, command: Command, state: GameState) -> None:
        # A load is a jump to an unrelated timeline; old snapshots no longer apply.
        if command is LOAD:
            self._history.clear()

    def _snapshot(self, state: GameState) -> None:
        self._history.append(deepcopy(state))

    def _back(self, ctx: CommandContext) -> None:
        if not self._history:
            ctx.notice = "There is nowhere to go back to."
            return
        ctx.state = self._history.pop()
        ctx.notice = "You step back."
