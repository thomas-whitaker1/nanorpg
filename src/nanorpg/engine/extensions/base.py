"""The engine's player-command extension point.

A :class:`Command` bundles everything one meta-command needs -- the words that
trigger it, the canonical word shown in help, and the behavior -- into a single
value the play loop can be handed without knowing what it does. The loop natively
understands only choice numbers and the :data:`QUIT` control signal; every other
meta-command is a module or an addon, composed in at construction time.

Commands act on a :class:`CommandContext`: a per-turn view of the player's state
and the story, which the loop reads back afterward. They report to the player by
setting :attr:`CommandContext.notice`. Stateful, lifecycle-aware features (such
as undo) are :class:`~nanorpg.engine.extensions.addons.Addon`\\ s instead.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from nanorpg.engine.models import Story
from nanorpg.engine.state import GameState

__all__ = [
    "QUIT",
    "QUIT_WORDS",
    "Command",
    "CommandContext",
    "Control",
    "build_registry",
    "help_text",
]


class Control(Enum):
    """A core control signal handled by the loop itself, not a command module."""

    QUIT = "quit"


#: The sole core-native intent besides a choice number: end the game.
QUIT = Control.QUIT

#: Words that always end the game. Quit is core (the loop must be able to
#: terminate), so these are recognized ahead of -- and reserved against -- any
#: command module's aliases.
QUIT_WORDS = frozenset({"quit", "q", "exit"})


@dataclass
class CommandContext:
    """A per-turn, mutable view of the game that a command may act on.

    The loop builds one of these, hands it to the command, then reads back
    :attr:`state` and :attr:`notice`. :attr:`commands` is the full enabled set,
    so a command (e.g. ``help``) can describe what is available.
    """

    story: Story
    save_path: Path
    state: GameState
    commands: Sequence[Command]
    notice: str | None = None


@dataclass(frozen=True)
class Command:
    """One opt-in player meta-command: its trigger words and its behavior.

    ``name`` is the canonical word shown in the help listing; ``aliases`` is the
    full set of words that trigger it (including ``name``). ``run`` mutates the
    :class:`CommandContext` it is handed.
    """

    name: str
    aliases: frozenset[str]
    run: Callable[[CommandContext], None]


def build_registry(commands: Iterable[Command]) -> dict[str, Command]:
    """Map every trigger word to its command, rejecting collisions.

    Raises :class:`ValueError` naming any word claimed by two commands or one
    that shadows a reserved quit word -- both are wiring mistakes worth failing
    loudly on at startup rather than silently dropping a command.
    """
    registry: dict[str, Command] = {}
    for command in commands:
        for word in command.aliases:
            if word in QUIT_WORDS:
                raise ValueError(
                    f"command {command.name!r} alias {word!r} is a reserved quit word"
                )
            if word in registry:
                raise ValueError(f"command alias {word!r} is defined twice")
            registry[word] = command
    return registry


def help_text(commands: Sequence[Command]) -> str:
    """The one-line command summary shown in response to ``help``.

    Generated from the enabled commands (plus the core ``quit``) so it can never
    drift from what the prompt actually accepts.
    """
    words = [command.name for command in commands]
    words.append("quit")
    return "Commands: a number to pick a choice, or " + " / ".join(words) + "."
