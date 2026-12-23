"""A status-bar addon: a configured HUD of vars (and optionally inventory).

This is the reference *contributor* addon and the example of a key pattern: the
core engine is story-agnostic and cannot know which vars matter, so the choice of
what to display lives here, in an opt-in addon configured per game --
``StatusLineAddon(vars=("vigor", "charis"))`` -- rather than anywhere in the
engine. It is therefore not part of :func:`default_addons`; enable it explicitly
via ``Game(addons=[...])``.

The bar is one compact line while it fits the text width; past it the bar
wraps onto further lines, breaking only between items (a label always stays
with its value).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from nanorpg.engine.extensions.addons import Addon, DeclaredState
from nanorpg.engine.models import CONTENT_SHAPE
from nanorpg.engine.renderer import TEXT_WIDTH
from nanorpg.engine.state import GameState

__all__ = ["StatusLineAddon"]


class StatusLineAddon(Addon):
    """Draws a one-line status bar of the configured vars, flags and inventory."""

    def __init__(
        self,
        *,
        vars: Sequence[str | tuple[str, str]] = (),
        items: bool = False,
        flags: Sequence[str | tuple[str, str]] = (),
        width: int = TEXT_WIDTH,
    ) -> None:
        # (name, label shown for it), in declaration order. A bare name is its
        # own label.
        self._vars = _pairs(vars)
        self._items = items
        self._flags = _pairs(flags)
        self._width = width

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> StatusLineAddon:
        """Parse a status declaration: ``vars``, ``flags`` and an ``items`` flag.

        ``vars`` and ``flags`` are each a list of names (shown as themselves)
        or an object mapping a name to the label a player sees instead.
        """
        CONTENT_SHAPE.check_keys(options, {"vars", "items", "flags"}, noun="option")
        return cls(
            vars=_labels(options.get("vars", []), "vars"),
            items=CONTENT_SHAPE.ensure_bool(options.get("items", False), "'items'"),
            flags=_labels(options.get("flags", []), "flags"),
        )

    def declared_state(self) -> DeclaredState:
        """Declare what the bar shows, so the author lint does not read the
        HUD's own vars, flags and items as state nothing ever observes."""
        return DeclaredState(
            vars=tuple(name for name, _label in self._vars),
            inventory=self._items,
            flags=tuple(name for name, _label in self._flags),
        )

    def header_lines(self, state: GameState) -> Sequence[str]:
        segments = [
            f"{label} {_format(state.vars.get(name, 0))}" for name, label in self._vars
        ]
        shown = [label for name, label in self._flags if name in state.flags]
        if shown:
            # Only the flags that are set: an unset one is simply not there yet.
            segments.append(", ".join(shown))
        if self._items:
            held = ", ".join(state.inventory) if state.inventory else "(none)"
            segments.append(f"items: {held}")
        return _wrap_segments(segments, self._width)


#: Between two items on one line of the bar.
_GAP: Final = "   "


def _wrap_segments(segments: Sequence[str], width: int) -> tuple[str, ...]:
    """Pack whole items onto lines of at most ``width`` columns.

    A line breaks only between items, never inside one, so an item wider than
    the line stands alone on its own line rather than being split.
    """
    lines: list[str] = []
    for segment in segments:
        if lines and len(lines[-1]) + len(_GAP) + len(segment) <= width:
            lines[-1] += _GAP + segment
        else:
            lines.append(segment)
    return tuple(lines)


def _pairs(entries: Sequence[str | tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """Normalize names and (name, label) pairs to pairs."""
    return tuple((e, e) if isinstance(e, str) else e for e in entries)


def _labels(value: Any, option: str) -> tuple[tuple[str, str], ...]:
    """A ``vars``/``flags`` option as (name, label) pairs.

    A list of names shows each as itself; an object maps a name to the label a
    player sees instead.
    """
    if isinstance(value, dict):
        pairs: list[tuple[str, str]] = []
        for name, label in value.items():
            CONTENT_SHAPE.check_printable(name, f"'{option}' name")
            pairs.append(
                (name, CONTENT_SHAPE.ensure_str(label, f"'{option}' {name!r}"))
            )
        return tuple(pairs)
    names = CONTENT_SHAPE.ensure_str_list(value, f"'{option}' (a list or an object)")
    return _pairs(names)


#: Past this magnitude a float no longer holds every integer exactly, so a
#: whole-looking value is shown in ``g`` notation rather than as false digits.
_EXACT_LIMIT: Final = 2**53


def _format(value: float) -> str:
    """Render a var value without a trailing ``.0`` (3.0 -> "3", 2.5 -> "2.5").

    Whole numbers print in full (``1234567``, not ``g``'s ``1.23457e+06``); an
    ``int`` is exact at any size, so it never goes through a float at all.
    """
    if isinstance(value, int):
        return str(value)
    if value.is_integer() and abs(value) < _EXACT_LIMIT:
        return str(int(value))
    return f"{value:g}"
