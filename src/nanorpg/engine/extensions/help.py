"""The ``help`` command: list everything you can type at the prompt.

The listing is generated from the commands actually enabled (via
:func:`help_text`), so it always matches the prompt's behavior.
"""

from __future__ import annotations

from nanorpg.engine.extensions.base import Command, CommandContext, help_text

__all__ = ["HELP"]


def _run(ctx: CommandContext) -> None:
    ctx.notice = help_text(ctx.commands)


HELP = Command(name="help", aliases=frozenset({"help", "h", "?"}), run=_run)
