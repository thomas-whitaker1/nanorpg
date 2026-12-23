"""A part of a story an author owns: scenes picked by id prefix and by file.

On a story of hundreds of scenes, several authors each own a *slice*: a
scene-id prefix (``e2_``), its own scene files, or both -- two slices may
share a prefix and be told apart only by file. A reading or checking tool
narrowed to a :class:`Scope` answers about that slice only, so a small model's
context is spent on its own scenes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from nanorpg.engine.models import Condition, Story
from nanorpg_mcp.results import Result, located_in

__all__ = ["SCOPE_FILE_HELP", "SCOPE_PREFIX_HELP", "Scope", "file_key", "scope_for"]

#: What the ``prefix`` argument means, shared by every tool that takes it.
SCOPE_PREFIX_HELP: Final = (
    "Optional: only scenes whose id starts with this, e.g. 'e2_' -- the part "
    "of a large story you own. Omit for every scene."
)

#: What the ``files`` argument means, shared by every tool that takes it.
SCOPE_FILE_HELP: Final = (
    "Optional: only scenes in these scene files, e.g. ['e3_camp', "
    "'e3_abbey'] (scenes/<name>.json). Combines with prefix (a scene must "
    "match both). Omit for every file."
)


#: How a story-wide lint finding names the key it is about.
_NAMED_KEY: Final = re.compile(r"(?:flag|item|var) '([^']*)'")


def file_key(name: str) -> str:
    """A scene file as the tools name it: ``scenes/<stem>.json``.

    Accepts ``x``, ``x.json`` or ``scenes/x.json``, so an author can write the
    file however the answers showed it.
    """
    stem = name.strip().replace("\\", "/").removeprefix("scenes/")
    return f"scenes/{stem.removesuffix('.json')}.json"


@dataclass(frozen=True)
class Scope:
    """The scenes a narrowed answer covers, and how they were picked."""

    prefix: str | None
    files: tuple[str, ...]
    scenes: frozenset[str]
    keys: frozenset[str] = frozenset()

    @property
    def narrowed(self) -> bool:
        """True when the caller asked for part of the story."""
        return self.prefix is not None or bool(self.files)

    def describe(self) -> Result:
        """The filter, echoed in an answer so the caller sees what it asked."""
        shown: Result = {}
        if self.prefix is not None:
            shown["prefix"] = self.prefix
        if self.files:
            shown["files"] = list(self.files)
        shown["scenes"] = len(self.scenes)
        return shown

    def holds(self, record: Result) -> bool:
        """Whether a problem record belongs to this scope.

        A problem located in a scene belongs to the scope holding that scene
        (one about several scenes, to a scope holding any of them).
        One about no scene in particular belongs to it when it names a key
        (``flag 'x' ...``) one of its scenes sets or reads, or when it is an
        error (a story-wide error is everybody's); other story-wide notes (an
        unused term, unused art) are counted elsewhere.
        """
        if record.get("scene") is not None:
            return located_in(record, self.scenes)
        named = _NAMED_KEY.match(record["message"])
        if named is not None:
            return named.group(1) in self.keys
        return bool(record["severity"] == "error")


def scope_for(
    story: Story,
    files: Mapping[str, str],
    prefix: str | None,
    wanted_files: Iterable[str] | None,
) -> Scope:
    """The scope of ``story``'s scenes (located by ``files``) under the filters."""
    keys = tuple(dict.fromkeys(file_key(f) for f in wanted_files or ()))
    chosen = frozenset(
        sid
        for sid in story.scenes
        if (prefix is None or sid.startswith(prefix))
        and (not keys or files.get(sid) in keys)
    )
    return Scope(prefix, keys, chosen, _touched(story, chosen))


def _touched(story: Story, scenes: Iterable[str]) -> frozenset[str]:
    """Every flag, item and var name ``scenes`` set or read."""
    names: set[str] = set()

    def reads(condition: Condition | None) -> None:
        if condition is not None:
            names.update(condition.read_flags(), condition.read_items())
            names.update(condition.read_vars())

    for scene_id in scenes:
        scene = story.scenes[scene_id]
        for choice in scene.choices:
            for gate in choice.gates:
                reads(gate)
            if choice.effect is not None:
                names.update(name for name, _value in choice.effect.set_flags)
                names.update(choice.effect.add_items, choice.effect.remove_items)
                names.update(op.name for op in choice.effect.var_ops)
        for paragraph in scene.paragraphs:
            reads(paragraph.condition)
        if scene.region is not None:
            reads(scene.region.assume)
    return frozenset(names)
