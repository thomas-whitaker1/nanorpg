"""Render scenes to a terminal.

Clears the screen, draws the title, optional ASCII art, wrapped text, and the
numbered choice list. Color is emitted only when the output stream is a TTY and
``NO_COLOR`` is unset (and ``TERM`` is not ``dumb``); otherwise everything
degrades to plain text. Structural characters are ASCII-only so the layout
survives a dumb terminal — color is the only thing that ever varies.
"""

from __future__ import annotations

import os
import sys
import textwrap
from collections.abc import Sequence
from typing import TextIO

from nanorpg.engine.models import Choice, Scene

__all__ = ["Renderer", "should_colorize"]

# ANSI SGR codes. Combined per styled span and always closed with _RESET.
_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_FG_TITLE = "\033[33m"  # amber
_FG_CHOICE = "\033[32m"  # green
_FG_ERROR = "\033[31m"  # red
_FG_NOTICE = "\033[36m"  # cyan
_CLEAR = "\033[2J\033[H"  # clear screen + cursor home

_MARGIN = "  "
_CHOICE_MARGIN = "    "
_DEFAULT_WIDTH = 70
#: Columns of text after the margin at the default width: what scene text wraps
#: at, and what a contributed header line must fit in.
TEXT_WIDTH = _DEFAULT_WIDTH - len(_MARGIN)


def _safe_isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def should_colorize(stream: TextIO) -> bool:
    """Whether ANSI color is appropriate for ``stream``.

    Honors the ``NO_COLOR`` convention and ``TERM=dumb``, and requires a TTY.
    """
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return _safe_isatty(stream)


class Renderer:
    """Draws scenes to a text stream, with color and screen-clearing optional.

    ``color`` / ``clear`` default to auto-detection from the stream but can be
    forced (handy for tests and for ``--no-color``).
    """

    def __init__(
        self,
        stream: TextIO | None = None,
        *,
        color: bool | None = None,
        clear: bool | None = None,
        width: int = _DEFAULT_WIDTH,
    ) -> None:
        self.stream: TextIO = stream if stream is not None else sys.stdout
        self.width = width
        self.use_color = should_colorize(self.stream) if color is None else color
        self.clear_screen = _safe_isatty(self.stream) if clear is None else clear

    def _style(self, text: str, *codes: str) -> str:
        if not self.use_color or not codes:
            return text
        return f"{''.join(codes)}{text}{_RESET}"

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def clear(self) -> None:
        if self.clear_screen:
            self._write(_CLEAR)

    def prompt_text(self) -> str:
        """The styled string handed to the input reader as its prompt."""
        return self._style(f"{_MARGIN}> ", _DIM)

    def render_scene(
        self,
        title: str,
        scene: Scene,
        art: str | None,
        choices: list[tuple[int, Choice]],
        *,
        locked: Sequence[str] = (),
        notice: str | None = None,
        header_lines: Sequence[str] = (),
        command_hint: str = "",
    ) -> None:
        """Draw one full screen: title, art, text, and either choices or ending.

        ``header_lines`` are addon-contributed lines (e.g. a status bar) drawn
        verbatim under the title rule; they are not wrapped, so a contributor is
        responsible for keeping each within :data:`TEXT_WIDTH`. ``command_hint``
        names how to reach meta-commands (e.g. ``"'help' for commands"``); when
        empty -- a game with no commands -- the prompt advertises none.
        """
        self.clear()
        out: list[str] = [
            self._style(f"{_MARGIN}{title}", _BOLD, _FG_TITLE),
            self._style(
                f"{_MARGIN}{'=' * min(len(title), self.width - len(_MARGIN))}", _DIM
            ),
        ]
        out.extend(self._style(f"{_MARGIN}{line}", _DIM) for line in header_lines)
        out.append("")
        if art:
            out.extend(art.splitlines())
            out.append("")
        out.extend(self._wrap(scene.text))
        out.append("")

        if choices:
            for number, (_index, choice) in enumerate(choices, start=1):
                self._append_choice(out, number, choice.label)
            self._append_locked(out, locked)
            out.append("")
            choice_hint = (
                f"(type a number, or {command_hint})"
                if command_hint
                else "(type a number)"
            )
            out.append(self._style(f"{_MARGIN}{choice_hint}", _DIM))
        else:
            self._append_locked(out, locked)
            out.append(self._style(f"{_MARGIN}~ THE END ~", _BOLD, _FG_TITLE))
            out.append("")
            ending_hint = (
                f"(type {command_hint})" if command_hint else "(this is an ending)"
            )
            out.append(self._style(f"{_MARGIN}{ending_hint}", _DIM))

        if notice:
            out.append("")
            out.append(self._style(f"{_MARGIN}{notice}", _FG_NOTICE))

        self._write("\n".join(out) + "\n\n")

    def render_menu(
        self,
        title: str,
        options: Sequence[str],
        *,
        hint: str,
        notice: str | None = None,
    ) -> None:
        """Draw a numbered selection menu: title, options, and a hint line.

        Used by the launcher to pick a story; shares the title/choice styling of
        :meth:`render_scene` so the menu and the game look like one program.
        """
        self.clear()
        out: list[str] = [
            self._style(f"{_MARGIN}{title}", _BOLD, _FG_TITLE),
            self._style(
                f"{_MARGIN}{'=' * min(len(title), self.width - len(_MARGIN))}", _DIM
            ),
            "",
        ]
        for number, label in enumerate(options, start=1):
            self._append_choice(out, number, label)
        out.append("")
        out.append(self._style(f"{_MARGIN}{hint}", _DIM))
        if notice:
            out.append("")
            out.append(self._style(f"{_MARGIN}{notice}", _FG_NOTICE))
        self._write("\n".join(out) + "\n\n")

    def _append_choice(self, out: list[str], number: int, label: str) -> None:
        """Append a numbered option, long labels wrapped under their first word."""
        marker = f"{number})"
        first, *rest = self._hang(f"{marker} ", label)
        styled = self._style(marker, _BOLD, _FG_CHOICE)
        out.extend([first.replace(marker, styled, 1), *rest])

    def _append_locked(self, out: list[str], locked: Sequence[str]) -> None:
        """Append dimmed, unselectable hint lines for currently barred choices."""
        for text in locked:
            out.extend(self._style(line, _DIM) for line in self._hang("- ", text))

    def _hang(self, marker: str, text: str) -> list[str]:
        """``text`` after ``marker``, wrapped with a hanging indent."""
        lead = f"{_CHOICE_MARGIN}{marker}"
        return textwrap.wrap(
            text,
            width=self.width,
            initial_indent=lead,
            subsequent_indent=" " * len(lead),
        ) or [lead]

    def _wrap(self, text: str) -> list[str]:
        lines: list[str] = []
        for paragraph in text.split("\n"):
            if not paragraph.strip():
                lines.append("")
                continue
            for line in textwrap.wrap(paragraph, width=self.width - len(_MARGIN)):
                lines.append(f"{_MARGIN}{line}")
        return lines

    def show_error(self, message: str) -> None:
        self._write(self._style(f"{_MARGIN}{message}", _FG_ERROR) + "\n")
