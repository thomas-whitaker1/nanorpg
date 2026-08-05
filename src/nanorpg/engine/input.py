"""Read and interpret the player's input at a scene prompt.

The player types a choice number (1-based, as displayed) or a meta-command.
:func:`parse_input` is a pure function over the raw string and a command
registry; :func:`prompt` wraps it in a re-prompt loop and turns end-of-input
into a graceful quit. The set of meta-commands is not known here -- it is passed
in as a registry -- so commands stay modular (see :mod:`nanorpg.engine.extensions`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from nanorpg.engine.extensions.base import QUIT, QUIT_WORDS, Command, Control

__all__ = ["parse_choice_number", "parse_input", "prompt"]

#: Longest run of digits accepted as a choice number. Any real menu is far
#: shorter than this; the bound is what keeps ``int()`` below CPython's
#: 4300-digit conversion limit.
_MAX_CHOICE_DIGITS = 6


def parse_choice_number(token: str, num_choices: int) -> int | None:
    """Return the 0-based position named by a 1-based choice number, or ``None``.

    ``str.isdigit()`` alone is not a safe guard for ``int()``: it is also true
    for non-ASCII digit forms (a superscript two, say) that ``int()`` rejects,
    and for digit runs past CPython's conversion limit. Gating on ASCII and a
    short length keeps a pasted glyph or a long paste an ordinary re-prompt
    instead of a traceback. Shared with the CLI's launcher menu so the two
    prompts cannot drift.
    """
    if len(token) > _MAX_CHOICE_DIGITS or not (token.isascii() and token.isdigit()):
        return None
    number = int(token)
    if 1 <= number <= num_choices:
        return number - 1
    return None


def parse_input(
    raw: str, num_choices: int, registry: Mapping[str, Command]
) -> int | Command | Control | None:
    """Interpret one line of input against the offered choices and ``registry``.

    Returns the 0-based position of the chosen option (among the currently
    offered choices), the :data:`QUIT` control signal, a :class:`Command`, or
    ``None`` if the input is neither a valid choice number nor a known word.
    """
    token = raw.strip().lower()
    if token in QUIT_WORDS:
        return QUIT
    if token in registry:
        return registry[token]
    return parse_choice_number(token, num_choices)


def prompt(
    num_choices: int,
    registry: Mapping[str, Command],
    *,
    read: Callable[[str], str] = input,
    on_error: Callable[[str], None] = lambda _message: None,
    prompt_text: str = "> ",
    command_hint: str = "",
) -> int | Command | Control:
    """Read until a valid choice or command is entered.

    ``read`` is injectable for testing. End-of-input or an interrupt at the
    prompt is treated as :data:`QUIT` so play always ends cleanly. ``command_hint``
    names how to reach meta-commands and is omitted from the re-prompt guidance
    when empty (a game with no commands).
    """
    while True:
        try:
            raw = read(prompt_text)
        except (EOFError, KeyboardInterrupt):
            return QUIT
        result = parse_input(raw, num_choices, registry)
        if result is not None:
            return result
        suffix = f", or {command_hint}" if command_hint else ""
        if num_choices:
            on_error(f"Enter a number from 1 to {num_choices}{suffix}.")
        else:
            tail = f" Type {command_hint}." if command_hint else ""
            on_error(f"This is an ending.{tail}")
