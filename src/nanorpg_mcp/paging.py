"""Keep an answer small: one page of a long list, and how to get the rest.

A small model reads every byte of an answer, so a list that grows with the
story -- scenes, keys, problems -- is cut into pages. The answer then says
which page it holds and how many there are, and its ``next_steps`` name the
call that returns the next one.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, TypeVar

from nanorpg_mcp.results import ArgumentError, Result

__all__ = [
    "PAGE_KEYS",
    "PAGE_PROBLEMS",
    "PAGE_SCENES",
    "counts",
    "page_of",
    "pages_of",
    "past_the_end",
]

#: Scenes per page of a story overview.
PAGE_SCENES: Final = 30

#: Keys (flags, items and vars together) per page of a story overview.
PAGE_KEYS: Final = 60

#: Problems per page of a check.
PAGE_PROBLEMS: Final = 40

T = TypeVar("T")


def page_of(items: Sequence[T], page: int, size: int) -> tuple[list[T], Result]:
    """Page ``page`` (from 1) of ``items``, and a note saying where it is.

    A page past the last is empty; the caller decides whether that is an
    error (it is not when another list on the same page still has items).
    """
    first = (page - 1) * size
    shown = list(items[first : first + size])
    note: Result = {"page": page, "pages": pages_of(items, size)}
    if shown:
        note["showing"] = f"{first + 1}-{first + len(shown)} of {len(items)}"
    else:
        note["showing"] = f"none of {len(items)}"
    return shown, note


def pages_of(items: Sequence[object], size: int) -> int:
    """How many pages of ``size`` hold ``items`` (at least one)."""
    return max(1, -(-len(items) // size))


def past_the_end(page: int, pages: int, what: str) -> ArgumentError:
    """The error for asking for page ``page`` of ``pages``."""
    return ArgumentError(
        f"page {page} is past the last page of {what} ({pages})",
        [f"Pass a page from 1 to {pages}, or omit page."],
    )


def counts(problems: Sequence[Result]) -> dict[str, int]:
    """How many problems of each code, most common first."""
    found: dict[str, int] = {}
    for record in problems:
        found[record["code"]] = found.get(record["code"], 0) + 1
    return dict(sorted(found.items(), key=lambda kv: (-kv[1], kv[0])))
