"""Shape checks for parsed JSON, with author-facing error messages.

Every layer that reads JSON -- the loader, the model parsers, the bundle
importer, an addon's options, the save file -- has the same job: confirm a value
that ``json.loads`` typed as ``Any`` is the shape the format promises, and say
so in a message the person who wrote the file can act on. Only the exception
type differs (content is a :class:`~nanorpg.engine.models.ContentError`, a save
is a :class:`~nanorpg.engine.save.SaveError`), so the checks are gathered here
once and bound to an exception when a module makes its checker.

A string's *characters* are checked here too, not just its type: every string a
story file carries is eventually printed, so :meth:`ShapeChecker.check_printable`
holds principle 2's "printable ASCII only" rule and every ``ensure_str`` runs it.

This is the base of the module stack: it imports only stdlib and knows nothing
about stories, which is why the exception is injected rather than imported.
"""

from __future__ import annotations

import difflib
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

__all__ = ["ShapeChecker", "shown"]

#: Anything a story (or save) string may not contain: every character outside
#: printable ASCII, tab and newline excepted. Tab and newline are how art and
#: prose lay themselves out; everything else is either a terminal escape or
#: mojibake on a dumb terminal.
_NOT_PRINTABLE: Final = re.compile(r"[^\x20-\x7e\t\n]")


#: How much of a found string a message quotes back before cutting it short.
_SHOWN_CHARS: Final = 24


def shown(value: Any) -> str:
    """Name a found JSON value for a message: ``'yes'``, ``5``, ``a list``...

    A message that says what it *found*, not just what it wanted, lets an
    author see the mistake without opening the file. Strings go through
    ``ascii()`` -- every message is ASCII and a found string is untrusted --
    and are cut short; containers are named by kind, not dumped.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    text = ascii(value) if isinstance(value, str) else repr(value)
    if len(text) > _SHOWN_CHARS:
        text = text[:_SHOWN_CHARS] + "..."
    return text


@dataclass(frozen=True)
class ShapeChecker:
    """Type checks for raw JSON that raise ``error`` when a value is wrong.

    Each check takes the value and ``what`` it is -- the name the message leads
    with, e.g. ``"choice 'label'"`` yields ``choice 'label' must be a string``.
    Inputs are ``Any`` because that is what ``json.loads`` yields. ``limit``
    bounds the magnitude :meth:`ensure_number` accepts, for a format whose
    numbers must add up exactly (story content).
    """

    error: type[Exception]
    #: When set, a number whose magnitude is at or above this is refused too.
    limit: float | None = None

    def ensure_dict(self, value: Any, what: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise self.error(f"{what} must be an object (got {shown(value)})")
        return value

    def ensure_str(self, value: Any, what: str) -> str:
        if not isinstance(value, str):
            raise self.error(f"{what} must be a string (got {shown(value)})")
        self.check_printable(value, what)
        return value

    def ensure_str_list(self, value: Any, what: str) -> tuple[str, ...]:
        if not isinstance(value, list):
            raise self.error(f"{what} must be a list of strings (got {shown(value)})")
        for item in value:
            if not isinstance(item, str):
                raise self.error(
                    f"{what} must be a list of strings (got {shown(item)} in it)"
                )
        for item in value:
            self.check_printable(item, what)
        return tuple(value)

    def ensure_list(self, value: Any, what: str) -> list[Any]:
        if not isinstance(value, list):
            raise self.error(f"{what} must be a list (got {shown(value)})")
        return value

    def ensure_number(self, value: Any, what: str) -> float:
        # bool is a subclass of int; reject it so `true` is never read as 1.
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise self.error(f"{what} must be a number (got {shown(value)})")
        # json.loads accepts NaN/Infinity and integers far beyond a float's
        # range. Either one breaks arithmetic, formatting or state dedup later,
        # far from the file that caused it, so both are refused here.
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise self.error(f"{what} must be a finite number of sensible size")
        if self.limit is not None and abs(value) >= self.limit:
            raise self.error(
                f"{what} is {shown(value)}, too large: a number in a story must "
                f"lie between -{int(self.limit)} and {int(self.limit)} (exclusive). "
                "Past that, whole numbers stop adding up exactly, and play and "
                "--check could disagree; use a smaller scale"
            )
        return value

    def ensure_version(self, value: Any, expected: int, what: str) -> None:
        """Require a format's ``version`` tag to be exactly the int ``expected``.

        ``==`` alone would accept ``true`` for 1 and ``2.0`` for 2, so the type
        is checked too: a version tag is a contract, not a number to coerce.
        """
        if type(value) is not int or value != expected:
            raise self.error(
                f"unsupported {what} version {value!r} (expected {expected})"
            )

    def ensure_bool(self, value: Any, what: str) -> bool:
        if not isinstance(value, bool):
            raise self.error(f"{what} must be true or false (got {shown(value)})")
        return value

    def check_printable(self, text: str, what: str) -> None:
        """Reject anything outside printable ASCII (tab and newline excepted).

        Content is data from a file the player did not write, and every string
        in it is eventually printed: an escape sequence smuggled into art or
        prose could wipe or spoof the terminal, and a non-ASCII character shows
        up as mojibake on a dumb one. So principle 2's "ASCII-only output" is
        enforced where the string is parsed rather than trusted to the author.

        The offender is named by code point, never quoted -- reproducing it in
        the message would print the very character being refused.
        """
        match = _NOT_PRINTABLE.search(text)
        if match is None:
            return
        code = ord(match.group())
        if code < 0x80:
            kind = f"control character (0x{code:02x})"
        else:
            kind = f"non-ASCII character (U+{code:04X})"
        raise self.error(
            f"{what} contains a {kind} at position {match.start()}; "
            f"only printable ASCII, tabs and newlines are allowed"
        )

    def duplicate_key_hook(
        self, what: str
    ) -> Callable[[list[tuple[str, Any]]], dict[str, Any]]:
        """Build a ``json.loads`` ``object_pairs_hook`` that refuses repeated keys.

        ``json.loads`` keeps the *last* of a repeated key and drops the rest, so
        a scene defined twice in one file -- or a field written twice in one
        scene -- silently disappears. That is an author typo, the same category
        :meth:`check_keys` guards, so it is refused where the file is parsed.
        ``what`` names the file the message leads with.
        """

        def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    # The key is quoted back below, and repr() escapes control
                    # characters but not non-ASCII ones -- so check it first,
                    # exactly as check_keys does with an unknown field name.
                    self.check_printable(key, "duplicate key name")
                    raise self.error(f"{what}: duplicate key {key!r}")
                result[key] = value
            return result

        return hook

    def check_keys(
        self,
        d: Mapping[str, Any],
        allowed: set[str],
        what: str = "",
        *,
        noun: str = "field",
    ) -> None:
        """Reject keys outside ``allowed`` -- the author-typo defense.

        ``what`` names the object being checked; omit it where the caller
        already supplies that context (an addon reading its options, which the
        registry prefixes with the addon's name). ``noun`` is what the rejected
        keys are called: an addon has options, content has fields.
        """
        extra = sorted(set(d) - allowed)
        if not extra:
            return
        # The message quotes the offending keys back, so they must be printable
        # before they are interpolated -- an unknown key is author input too.
        for key in extra:
            self.check_printable(key, f"unknown {noun} name")
        names = ", ".join(_with_suggestion(key, allowed) for key in extra)
        subject = ""
        if what:
            subject = f"{what} has "
        raise self.error(f"{subject}unknown {noun}(s): {names}")


def _with_suggestion(key: str, allowed: set[str]) -> str:
    """``key`` quoted, plus the allowed name it was probably meant to be."""
    close = difflib.get_close_matches(key, sorted(allowed), n=1, cutoff=0.6)
    hint = f" (did you mean {close[0]!r}?)" if close else ""
    return f"{key!r}{hint}"
