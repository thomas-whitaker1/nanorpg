"""Opt-in engine extensions: player commands and lifecycle-aware addons.

Two extension points live here. A :class:`Command` is a stateless reaction to a
typed word (reset, save, load, inventory, help); an :class:`Addon` is a cohesive
feature that may also hold state and observe the loop (undo). :data:`DEFAULT_COMMANDS`
and :func:`default_addons` reproduce the engine's built-in behavior; a game can
be handed any subset (or none) to opt features in or out without touching the
loop. See :mod:`nanorpg.engine.extensions.base` and
:mod:`nanorpg.engine.extensions.addons` for the two contracts.
"""

from __future__ import annotations

from collections.abc import Sequence

from nanorpg.engine.extensions.addons import Addon, DeclaredState
from nanorpg.engine.extensions.base import (
    QUIT,
    QUIT_WORDS,
    Command,
    CommandContext,
    Control,
    build_registry,
    help_text,
)
from nanorpg.engine.extensions.help import HELP
from nanorpg.engine.extensions.inventory import INVENTORY
from nanorpg.engine.extensions.locked import LockedHintsAddon
from nanorpg.engine.extensions.reset import RESET
from nanorpg.engine.extensions.save_load import LOAD, SAVE
from nanorpg.engine.extensions.status import StatusLineAddon
from nanorpg.engine.extensions.undo import UndoAddon
from nanorpg.engine.models import AddonSpec, ContentError

#: The commands enabled by default (excluding any an addon contributes, such as
#: undo's ``back``). The order here is the order they appear in the ``help``
#: listing, ahead of addon-contributed commands.
DEFAULT_COMMANDS: tuple[Command, ...] = (RESET, SAVE, LOAD, INVENTORY, HELP)

#: The engine's addon catalog: the name a story may declare in ``meta.json`` ->
#: the addon class. This is the registry that turns inert :class:`AddonSpec`
#: data into live features, and the contract content depends on by name.
ADDON_REGISTRY: dict[str, type[Addon]] = {
    "undo": UndoAddon,
    "locked": LockedHintsAddon,
    "status": StatusLineAddon,
}


def build_addons(specs: Sequence[AddonSpec]) -> tuple[Addon, ...]:
    """Resolve a story's declared :class:`AddonSpec`\\ s into live addons.

    Each spec's name is looked up in :data:`ADDON_REGISTRY` and the addon parses
    its own options. An unrecognized name -- a story requiring an addon this
    engine build does not provide -- raises a :class:`ContentError` naming the
    available addons, as does any addon that rejects its options, and so does a
    name declared twice -- two undo addons would claim the same command, and two
    status bars would draw the HUD twice.
    """
    addons: list[Addon] = []
    seen: set[str] = set()
    for spec in specs:
        if spec.name in seen:
            raise ContentError(
                f"meta.json declares addon {spec.name!r} more than once; "
                "list each addon a single time"
            )
        seen.add(spec.name)
        factory = ADDON_REGISTRY.get(spec.name)
        if factory is None:
            available = ", ".join(sorted(ADDON_REGISTRY))
            raise ContentError(
                f"meta.json requires unknown addon {spec.name!r} "
                f"(available: {available})"
            )
        try:
            addons.append(factory.from_options(spec.options))
        except ContentError as err:
            raise ContentError(f"addon {spec.name!r}: {err}") from err
    return tuple(addons)


def default_addons() -> tuple[Addon, ...]:
    """Fresh instances of the engine's classic addon set (undo, locked hints).

    A convenience for embedding a game in Python with the historical defaults.
    The CLI does not use it: a CLI-launched game runs only the addons its
    ``meta.json`` declares (see :func:`build_addons`). Each call returns new
    instances because addons carry per-game state (see :class:`Addon`).
    """
    return (UndoAddon(), LockedHintsAddon())


__all__ = [
    "ADDON_REGISTRY",
    "DEFAULT_COMMANDS",
    "HELP",
    "INVENTORY",
    "LOAD",
    "QUIT",
    "QUIT_WORDS",
    "RESET",
    "SAVE",
    "Addon",
    "Command",
    "CommandContext",
    "Control",
    "DeclaredState",
    "LockedHintsAddon",
    "StatusLineAddon",
    "UndoAddon",
    "build_addons",
    "build_registry",
    "default_addons",
    "help_text",
]
