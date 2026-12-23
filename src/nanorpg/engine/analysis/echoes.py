"""Repeated prose: the same passage written into scenes one player reads.

Stories written by several hands -- or from a shared voice guide -- reuse a
good line word for word, so a character repeats himself across chapters.
The validator cannot see it and neither can a walk; this module is the
author lint that does, by hashing every run of :data:`PROSE_WINDOW` words.

A scene's prose is its ``text`` and every paragraph (whatever their
conditions); choice labels are UI and left out. Words are compared after
lowering case and dropping punctuation, so a changed comma does not hide a
copy. A passage counts once per scene, so a scene that repeats itself across
its own paragraphs (one shown per state) is never reported. Two scenes are
reported only when one playthrough can read both: one of them reaches the
other along the story graph. Endings, and the alternatives of one fork, can
never both be read, so text they share is fine. A passage the story lists
in ``meta.json``'s ``refrains`` is a deliberate refrain and is left out.

The cost is one pass over the prose plus a graph search per scene that
shares a passage -- an author lint, cheap enough for ``--validate``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from nanorpg.engine.analysis.findings import Finding, Severity
from nanorpg.engine.models import Story

__all__ = ["PROSE_WINDOW", "QUOTE_WORDS", "repeated_prose"]

#: How many words in a row two scenes must share to be reported. Calibrated
#: on an 840-scene, six-author story: at 7 words a third of the reports are
#: stock phrases ("looks at you for a long time"); at 10 nearly all are a
#: copied line, and recognizably the reuse an editor flagged by hand.
PROSE_WINDOW: Final = 10

#: The most words of a passage a report quotes before cutting it short.
QUOTE_WORDS: Final = 12

_WORD = re.compile(r"[A-Za-z0-9{}']+")

#: A word as it is compared, and where it sits in the text it came from.
_Word = tuple[str, int, int]
_Gram = tuple[str, ...]


@dataclass(frozen=True)
class _Unit:
    """One stretch of a scene's prose: its source text and its words."""

    text: str
    words: tuple[_Word, ...]


def _words(text: str) -> list[_Word]:
    """``text``'s words, lowered and stripped of quotes, with their spans."""
    found: list[_Word] = []
    for match in _WORD.finditer(text):
        word = match.group().strip("'").lower()
        if word:
            found.append((word, match.start(), match.end()))
    return found


def _without_refrains(
    words: list[_Word], refrains: Sequence[_Gram]
) -> list[list[_Word]]:
    """``words`` cut at every refrain, which drops out of the comparison."""
    pieces: list[list[_Word]] = []
    start = index = 0
    while index < len(words):
        for refrain in refrains:
            end = index + len(refrain)
            if tuple(w[0] for w in words[index:end]) == refrain:
                pieces.append(words[start:index])
                start = index = end
                break
        else:
            index += 1
    pieces.append(words[start:])
    return [piece for piece in pieces if piece]


def _units(story: Story) -> dict[str, list[_Unit]]:
    """Every scene's prose, cut into the units the lint compares."""
    refrains = [
        refrain
        for refrain in (tuple(w[0] for w in _words(r)) for r in story.refrains)
        if refrain
    ]
    units: dict[str, list[_Unit]] = {}
    for scene_id, scene in story.scenes.items():
        units[scene_id] = [
            _Unit(text, tuple(piece))
            for text in (scene.text, *(p.text for p in scene.paragraphs))
            for piece in _without_refrains(_words(text), refrains)
        ]
    return units


def _grams(unit: _Unit, window: int) -> list[_Gram]:
    words = [w[0] for w in unit.words]
    return [tuple(words[i : i + window]) for i in range(len(words) - window + 1)]


class _Reach:
    """Which scenes one playthrough can read together, searched on demand."""

    def __init__(self, story: Story) -> None:
        self._story = story
        self._seen: dict[str, frozenset[str]] = {}
        self._forks: dict[str, set[str]] = {
            scene_id: set() for scene_id in story.scenes
        }
        for scene_id, scene in story.scenes.items():
            for choice in scene.choices:
                if choice.goto in self._forks:
                    self._forks[choice.goto].add(scene_id)

    def _from(self, scene_id: str) -> frozenset[str]:
        if scene_id not in self._seen:
            seen = {scene_id}
            stack = [scene_id]
            while stack:
                for choice in self._story.scenes[stack.pop()].choices:
                    if choice.goto not in seen and choice.goto in self._story.scenes:
                        seen.add(choice.goto)
                        stack.append(choice.goto)
            self._seen[scene_id] = frozenset(seen)
        return self._seen[scene_id]

    def together(self, a: str, b: str) -> bool:
        """Whether a player can read ``a`` and ``b`` on their way, both.

        Two choices of one scene are the alternatives of a fork: reading
        both means coming back to it, and a venue's variants (one per
        state of a returning visit) share their opening by design.
        """
        if self._forks[a] & self._forks[b]:
            return False
        return b in self._from(a) or a in self._from(b)


@dataclass
class _Passage:
    """Scenes sharing one run of words, and the longest copy of it seen."""

    scenes: set[str]
    words: int
    quote: str


def _quote(unit: _Unit, first: int, last: int) -> str:
    """The source text of words ``first`` to ``last``, cut to a short quote."""
    cut = min(last, first + QUOTE_WORDS - 1)
    text = " ".join(unit.text[unit.words[first][1] : unit.words[cut][2]].split())
    return text + "..." if cut < last else text


class _Roots:
    """Union-find over n-grams: the runs that make up one passage."""

    def __init__(self) -> None:
        self._parent: dict[_Gram, _Gram] = {}

    def find(self, gram: _Gram) -> _Gram:
        parent = self._parent.setdefault(gram, gram)
        while parent != gram:
            grand = self._parent[parent]
            self._parent[gram] = grand
            gram, parent = parent, grand
        return gram

    def join(self, a: _Gram, b: _Gram) -> None:
        self._parent[self.find(a)] = self.find(b)


def _shared_runs(
    scene_id: str, grams: Sequence[_Gram], sharers: dict[_Gram, set[str]]
) -> list[tuple[str, int, int]]:
    """Each later scene sharing a run of ``grams``: ``(scene, first, end)``.

    ``first`` and ``end`` index ``grams`` (end exclusive). Only scenes that
    sort after ``scene_id`` are named, so each pair is compared once.
    """
    runs: list[tuple[str, int, int]] = []
    open_runs: dict[str, int] = {}
    for index, gram in enumerate([*grams, ()]):
        current = {b for b in sharers.get(gram, ()) if b > scene_id}
        for b in sorted(open_runs.keys() - current):
            runs.append((b, open_runs.pop(b), index))
        for b in sorted(current - open_runs.keys()):
            open_runs[b] = index
    return runs


def repeated_prose(story: Story, window: int = PROSE_WINDOW) -> list[Finding]:
    """A warning per passage of ``window``+ words two related scenes share."""
    units = _units(story)
    sharers: dict[_Gram, set[str]] = defaultdict(set)
    for scene_id, scene_units in units.items():
        for unit in scene_units:
            for gram in _grams(unit, window):
                sharers[gram].add(scene_id)
    reach = _Reach(story)
    roots = _Roots()
    passages: dict[_Gram, _Passage] = {}
    found: list[tuple[_Gram, str, str, int, str]] = []
    for a in sorted(units):
        for unit in units[a]:
            grams = _grams(unit, window)
            for b, first, end in _shared_runs(a, grams, sharers):
                if not reach.together(a, b):
                    continue
                for gram in grams[first + 1 : end]:
                    roots.join(grams[first], gram)
                last = end + window - 2
                found.append(
                    (grams[first], a, b, last - first + 1, _quote(unit, first, last))
                )
    for first_gram, a, b, length, quote in found:
        passage = passages.setdefault(roots.find(first_gram), _Passage(set(), 0, ""))
        passage.scenes |= {a, b}
        if length > passage.words:
            passage.words, passage.quote = length, quote
    return [
        _finding(sorted(p.scenes), p.words, p.quote)
        for p in sorted(passages.values(), key=lambda p: sorted(p.scenes))
    ]


def _finding(scenes: list[str], words: int, quote: str) -> Finding:
    named = ", ".join(repr(s) for s in scenes[:-1]) + f" and {scenes[-1]!r}"
    both = "both" if len(scenes) == 2 else "more than one of them"
    return Finding(
        Severity.WARNING,
        f"scenes {named} repeat a passage of {words} words, and one playthrough "
        f'can read {both}: "{quote}"',
        scene=scenes[0],
        scenes=tuple(scenes),
    )
