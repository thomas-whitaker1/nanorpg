"""A status-bar addon: a configured HUD of vars (and optionally inventory).

This is the reference *contributor* addon and the example of a key pattern: the
core engine is story-agnostic and cannot know which vars matter, so the choice of
what to display lives here, in an opt-in addon configured per game --
``StatusLineAddon(vars=("vigor", "charis"))`` -- rather than anywhere in the
engine. It is therefore not part of :func:`default_addons`; enable it explicitly
via ``Game(addons=[...])``.

The bar is a single compact line; with many vars it can exceed the width budget,
so keep the configured set modest (the renderer does not wrap header lines).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from nanorpg.engine.extensions.addons import Addon, DeclaredState
from nanorpg.engine.models import CONTENT_SHAPE
from nanorpg.engine.state import GameState

__all__ = ["StatusLineAddon"]


class StatusLineAddon(Addon):
    """Draws a one-line status bar of the configured vars and inventory."""

    def __init__(self, *, vars: Sequence[str] = (), items: bool = False) -> None:
        self._vars = tuple(vars)
        self._items = items

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> StatusLineAddon:
        """Parse a status declaration: a ``vars`` list and an ``items`` flag."""
        CONTENT_SHAPE.check_keys(options, {"vars", "items"}, noun="option")
        return cls(
            vars=CONTENT_SHAPE.ensure_str_list(options.get("vars", []), "'vars'"),
            items=CONTENT_SHAPE.ensure_bool(options.get("items", False), "'items'"),
        )

    def declared_state(self) -> DeclaredState:
        """Declare what the bar shows, so the author lint does not read the
        HUD's own vars and items as state nothing ever observes."""
        return DeclaredState(vars=self._vars, inventory=self._items)

    def header_lines(self, state: GameState) -> Sequence[str]:
        segments = [f"{name} {_format(state.vars.get(name, 0))}" for name in self._vars]
        if self._items:
            held = ", ".join(state.inventory) if state.inventory else "(none)"
            segments.append(f"items: {held}")
        if not segments:
            return ()
        return ("   ".join(segments),)


def _format(value: float) -> str:
    """Render a var value without a trailing ``.0`` (3.0 -> "3", 2.5 -> "2.5")."""
    return f"{value:g}"
