"""The ``inventory`` command: list the items the player is holding.

The ``status`` addon can show items on its one-line bar, but a long story
carries more than fit there, and a story without that addon shows none at all.
This command answers on demand instead. Items are listed in the order they
were picked up, which is the order the inventory keeps them in.
"""

from __future__ import annotations

from nanorpg.engine.extensions.base import Command, CommandContext

__all__ = ["INVENTORY"]


def _run(ctx: CommandContext) -> None:
    held = ctx.state.inventory
    if held:
        ctx.notice = "You are carrying: " + ", ".join(held) + "."
    else:
        ctx.notice = "You are not carrying anything."


INVENTORY = Command(name="inventory", aliases=frozenset({"inventory", "inv"}), run=_run)
