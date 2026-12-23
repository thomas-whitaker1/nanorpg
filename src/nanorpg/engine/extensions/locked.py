"""The locked-hints addon: tease barred paths instead of hiding them.

When a gated-out choice carries ``locked`` text, this addon surfaces it as a
dimmed, unselectable line beneath the choices -- a hint that a path exists but is
barred. Whether to tease or simply hide a barred choice is an authorial
presentation policy, not core loop behavior, so it lives in an opt-in addon (the
scene-aware sibling of :class:`~nanorpg.engine.extensions.status.StatusLineAddon`)
rather than in the engine. It is in :func:`default_addons`, so the default game
shows hints; a bare ``Game(addons=[])`` hides gated choices outright.
"""

from __future__ import annotations

from collections.abc import Sequence

from nanorpg.engine.extensions.addons import Addon
from nanorpg.engine.models import Scene
from nanorpg.engine.state import GameState, choice_key, evaluate

__all__ = ["LockedHintsAddon"]


class LockedHintsAddon(Addon):
    """Draws dimmed hints for ``scene`` choices currently barred by a condition."""

    def choice_notes(self, scene: Scene, state: GameState) -> Sequence[str]:
        """Locked-display texts for choices gated out by a failing condition.

        A choice with ``locked`` text whose ``if`` fails (and which is not an
        already-consumed one-time choice) is surfaced as a hint. Choices without
        ``locked`` text are simply omitted when gated out, and so is one whose
        ``when`` fails: that gate always hides.
        """
        notes: list[str] = []
        for index, choice in enumerate(scene.choices):
            if choice.locked is None:
                continue
            if choice.once and choice_key(scene.id, index) in state.consumed:
                continue
            if not evaluate(choice.when, state):
                continue
            if not evaluate(choice.condition, state):
                notes.append(choice.locked)
        return notes
