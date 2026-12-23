"""The engine's addon extension point: opt-in, lifecycle-aware features.

Where a :class:`~nanorpg.engine.extensions.base.Command` is a stateless reaction
to a typed word, an :class:`Addon` is a cohesive *feature*: it may contribute
commands, hold its own per-game state, and observe the play loop's lifecycle. The
loop calls an addon's hooks at well-defined moments; the hooks default to no-ops,
so a subclass overrides only what it needs.

Hooks come in three kinds. The lifecycle hooks are *observers*: they receive the
live :class:`GameState` but must treat it as read-only (copy it if they need to
retain it). :meth:`Addon.header_lines` and :meth:`Addon.choice_notes` are
*contributors*: they return ASCII the renderer draws. :meth:`Addon.declared_state`
is the one *offline* hook -- the play loop never calls it; it exists so a static
reader can tell what the addon puts on screen. Because an addon carries mutable
state, addons are instantiated per :class:`~nanorpg.engine.game.Game`, never
shared as module-level singletons.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from nanorpg.engine.extensions.base import Command
from nanorpg.engine.models import CONTENT_SHAPE, ContentError, Scene
from nanorpg.engine.state import GameState

__all__ = ["Addon", "DeclaredState"]


@dataclass(frozen=True)
class DeclaredState:
    """The player-visible state an addon surfaces outside of any condition.

    ``vars`` names the state variables the addon puts on screen; ``flags``
    names the flags it shows; ``inventory`` is true when it shows the whole
    inventory rather than named items. An addon that displays nothing returns
    the empty default.
    """

    vars: tuple[str, ...] = ()
    inventory: bool = False
    flags: tuple[str, ...] = ()


class Addon:
    """Base class for opt-in engine features. Override the hooks you need.

    The default :attr:`commands` is empty and every hook is a no-op, so a bare
    subclass adds nothing until it overrides something.
    """

    #: Commands this addon contributes to the enabled set.
    commands: tuple[Command, ...] = ()

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Addon:
        """Build an instance from a story's declared options (default: none).

        This is how a ``meta.json`` addon declaration becomes a live addon. The
        base rejects any options, so a configuration-free addon (undo, locked
        hints) needs no override; a configured addon (a status bar) overrides
        this to parse and validate its own options, owning that schema the way a
        model's ``from_dict`` owns its fields.
        """
        if options:
            # The names are quoted back, and they are author input like any
            # other key, so they must be printable before they are printed.
            for key in options:
                CONTENT_SHAPE.check_printable(key, "addon option name")
            names = ", ".join(repr(k) for k in sorted(options))
            raise ContentError(f"takes no options, got: {names}")
        return cls()

    def before_transition(self, state: GameState) -> None:
        """Called just before a numbered choice mutates and advances state."""

    def before_command(self, command: Command, state: GameState) -> None:
        """Called just before a meta-command runs, with the pre-run state."""

    def after_command(self, command: Command, state: GameState) -> None:
        """Called just after a meta-command runs, with the post-run state."""

    def header_lines(self, state: GameState) -> Sequence[str]:
        """Lines to draw verbatim under the title (e.g. a status bar).

        Unlike the lifecycle hooks above (observers that return nothing), this is
        a *contributor*: the renderer draws whatever ASCII lines it returns. Keep
        each line ASCII and within the width budget; the renderer does not wrap.
        """
        return ()

    def choice_notes(self, scene: Scene, state: GameState) -> Sequence[str]:
        """Dimmed, unselectable lines drawn beneath the choice list.

        The scene-aware *contributor* (e.g. teasing a barred path). Like
        :meth:`header_lines` the renderer draws these verbatim, but they sit with
        the choices and so are handed the current ``scene`` -- the capability a
        status bar does not need, which is why ``header_lines`` stays state-only.
        """
        return ()

    def declared_state(self) -> DeclaredState:
        """The player-visible state this addon surfaces (default: none).

        The *offline* hook: nothing in the play loop calls it. It exists for
        static readers -- the author lint behind ``nanorpg --check`` -- which
        otherwise cannot tell a var an addon displays from one the story writes
        and never reads back. An addon that shows state to the player must
        declare it here, or the lint will report the author's own HUD as a
        write-only mistake.
        """
        return DeclaredState()
