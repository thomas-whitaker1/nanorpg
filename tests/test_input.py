"""Input parsing and the re-prompt loop."""

from __future__ import annotations

import pytest

from nanorpg.engine.extensions import (
    DEFAULT_COMMANDS,
    HELP,
    LOAD,
    RESET,
    SAVE,
    Command,
    Control,
    UndoAddon,
    build_registry,
)
from nanorpg.engine.input import parse_input, prompt

# Build the registry the way Game does: base commands plus addon-contributed ones.
_UNDO = UndoAddon()
BACK = _UNDO.commands[0]
REGISTRY = build_registry((*DEFAULT_COMMANDS, *_UNDO.commands))


@pytest.mark.parametrize(
    ("raw", "num_choices", "expected"),
    [
        ("1", 3, 0),
        ("2", 3, 1),
        ("3", 3, 2),
        (" 2 ", 3, 1),
        ("0", 3, None),
        ("4", 3, None),
        ("-1", 3, None),
        ("", 3, None),
        ("two", 3, None),
        ("5", 0, None),
        # str.isdigit() is true for these but int() rejects them (or, for the
        # fullwidth digit, accepts a form this ASCII-only engine should not).
        ("\u00b2", 3, None),  # superscript two
        ("\uff11", 3, None),  # fullwidth one
        ("9" * 5000, 3, None),  # past CPython's 4300-digit int() limit
    ],
)
def test_parse_numbers(raw: str, num_choices: int, expected: int | None) -> None:
    assert parse_input(raw, num_choices, REGISTRY) == expected


def test_prompt_reprompts_on_digit_like_input_that_int_rejects() -> None:
    # These once raised ValueError out of the loop, killing play mid-game.
    inputs = iter(["\u00b2", "9" * 5000, "2"])
    errors: list[str] = []
    result = prompt(3, REGISTRY, read=lambda _p: next(inputs), on_error=errors.append)
    assert result == 1
    assert len(errors) == 2


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("save", SAVE),
        ("SAVE", SAVE),
        ("load", LOAD),
        ("back", BACK),
        ("undo", BACK),
        ("reset", RESET),
        ("restart", RESET),
        ("help", HELP),
        ("h", HELP),
        ("?", HELP),
        ("quit", Control.QUIT),
        ("q", Control.QUIT),
        ("exit", Control.QUIT),
        ("  Quit  ", Control.QUIT),
    ],
)
def test_parse_commands(raw: str, expected: Command | Control) -> None:
    assert parse_input(raw, 3, REGISTRY) is expected


def test_unknown_word_is_none() -> None:
    assert parse_input("frobnicate", 3, REGISTRY) is None


def test_empty_registry_ignores_command_words() -> None:
    # With no commands enabled, only numbers and the core quit words resolve.
    assert parse_input("reset", 3, {}) is None
    assert parse_input("quit", 3, {}) is Control.QUIT
    assert parse_input("2", 3, {}) == 1


def test_prompt_reprompts_until_valid() -> None:
    inputs = iter(["", "nope", "2"])
    errors: list[str] = []
    result = prompt(3, REGISTRY, read=lambda _p: next(inputs), on_error=errors.append)
    assert result == 1
    assert len(errors) == 2
    # The unhinted arm of a conditional expression: with no `command_hint`, the
    # guidance must end at the range and not trail off into ", or ...".
    assert errors == ["Enter a number from 1 to 3."] * 2


def test_prompt_eof_is_quit() -> None:
    def raise_eof(_prompt: str) -> str:
        raise EOFError

    assert prompt(3, REGISTRY, read=raise_eof) is Control.QUIT


def test_prompt_keyboard_interrupt_is_quit() -> None:
    def raise_interrupt(_prompt: str) -> str:
        raise KeyboardInterrupt

    assert prompt(3, REGISTRY, read=raise_interrupt) is Control.QUIT


def test_prompt_at_ending_uses_ending_hint() -> None:
    # With no numbered choices, invalid input gets the ending-specific message.
    inputs = iter(["7", "quit"])
    errors: list[str] = []
    result = prompt(0, REGISTRY, read=lambda _p: next(inputs), on_error=errors.append)
    assert result is Control.QUIT
    # Unhinted again: the notice stands alone, with no "Type ..." tail appended.
    assert errors == ["This is an ending."]
