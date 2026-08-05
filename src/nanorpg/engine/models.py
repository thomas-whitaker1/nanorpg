"""Typed content model for nanorpg stories.

These dataclasses are the only representation the rest of the engine sees: the
loader parses raw JSON into them, so no engine code ever pokes at raw dicts.

The content-error exceptions live here too. Every layer that touches content
(loader, validator, state) needs to raise or catch them, and putting them
beside the model keeps those modules from importing each other just for an
exception type. (A small, deliberate addition to the spec's module list.)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Self

from nanorpg.engine.shapes import ShapeChecker

__all__ = [
    "COMPARE_OPS",
    "CONTENT_SHAPE",
    "AddonSpec",
    "Choice",
    "Condition",
    "ContentError",
    "Effect",
    "Scene",
    "Story",
    "ValidationError",
    "VarCheck",
    "VarOp",
]


class ContentError(Exception):
    """A story is malformed or inconsistent.

    Messages are written for the person authoring the story, not for a stack
    trace: they name the offending scene/choice/field whenever possible.
    """


class ValidationError(ContentError):
    """Loaded content fails graph validation (dangling links, missing art...)."""


#: Numeric comparison operators usable in a condition's ``vars`` block.
COMPARE_OPS: Final = frozenset({"eq", "ne", "lt", "lte", "gt", "gte"})

#: Mutation operators usable in an effect's ``vars`` block.
_VAR_OPS: Final = frozenset({"inc", "set"})

#: Shape checks for raw content JSON, reporting problems as a
#: :class:`ContentError`. Shared by every layer that parses story content --
#: the loader, the bundle importer, and an addon reading its own options.
CONTENT_SHAPE: Final = ShapeChecker(ContentError)


# --------------------------------------------------------------------------- #
# Conditions
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class VarCheck:
    """A single numeric comparison on a state variable."""

    name: str
    op: str  # one of COMPARE_OPS
    value: float


@dataclass(frozen=True)
class Condition:
    """A choice gate. Every populated field must pass (logical AND)."""

    all_flags: tuple[str, ...] = ()
    any_flags: tuple[str, ...] = ()
    none_flags: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    var_checks: tuple[VarCheck, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "condition")
        CONTENT_SHAPE.check_keys(
            d, {"all", "any", "none", "items", "vars"}, "condition"
        )
        raw_vars = CONTENT_SHAPE.ensure_dict(d.get("vars", {}), "condition 'vars'")
        checks: list[VarCheck] = []
        for name, ops in raw_vars.items():
            # A var name is a JSON key, so no ensure_str has vetted it, and the
            # messages below quote it back.
            CONTENT_SHAPE.check_printable(name, "condition var name")
            what = f"condition var {name!r}"
            for op, val in CONTENT_SHAPE.ensure_dict(ops, what).items():
                if op not in COMPARE_OPS:
                    expected = ", ".join(sorted(COMPARE_OPS))
                    raise ContentError(
                        f"{what} has unknown operator {op!r} "
                        f"(expected one of: {expected})"
                    )
                checks.append(
                    VarCheck(name, op, CONTENT_SHAPE.ensure_number(val, what))
                )
        return cls(
            all_flags=CONTENT_SHAPE.ensure_str_list(
                d.get("all", []), "condition 'all'"
            ),
            any_flags=CONTENT_SHAPE.ensure_str_list(
                d.get("any", []), "condition 'any'"
            ),
            none_flags=CONTENT_SHAPE.ensure_str_list(
                d.get("none", []), "condition 'none'"
            ),
            items=CONTENT_SHAPE.ensure_str_list(
                d.get("items", []), "condition 'items'"
            ),
            var_checks=tuple(checks),
        )


# --------------------------------------------------------------------------- #
# Effects
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class VarOp:
    """A single mutation of a state variable (``inc`` adds, ``set`` assigns)."""

    name: str
    op: str  # "inc" | "set"
    value: float


@dataclass(frozen=True)
class Effect:
    """A state mutation applied when a choice is taken, before transitioning."""

    set_flags: tuple[tuple[str, bool], ...] = ()
    add_items: tuple[str, ...] = ()
    remove_items: tuple[str, ...] = ()
    var_ops: tuple[VarOp, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "effect")
        CONTENT_SHAPE.check_keys(d, {"flags", "items", "vars"}, "effect")

        raw_flags = CONTENT_SHAPE.ensure_dict(d.get("flags", {}), "effect 'flags'")
        flags: list[tuple[str, bool]] = []
        for name, val in raw_flags.items():
            CONTENT_SHAPE.check_printable(name, "effect flag name")
            flags.append(
                (name, CONTENT_SHAPE.ensure_bool(val, f"effect flag {name!r}"))
            )
        set_flags = tuple(flags)

        add_items: tuple[str, ...] = ()
        remove_items: tuple[str, ...] = ()
        if "items" in d:
            items = CONTENT_SHAPE.ensure_dict(d["items"], "effect 'items'")
            CONTENT_SHAPE.check_keys(items, {"add", "remove"}, "effect 'items'")
            add_items = CONTENT_SHAPE.ensure_str_list(
                items.get("add", []), "effect items 'add'"
            )
            remove_items = CONTENT_SHAPE.ensure_str_list(
                items.get("remove", []), "effect items 'remove'"
            )

        raw_vars = CONTENT_SHAPE.ensure_dict(d.get("vars", {}), "effect 'vars'")
        ops: list[VarOp] = []
        for name, raw_ops in raw_vars.items():
            CONTENT_SHAPE.check_printable(name, "effect var name")
            what = f"effect var {name!r}"
            for op, val in CONTENT_SHAPE.ensure_dict(raw_ops, what).items():
                if op not in _VAR_OPS:
                    raise ContentError(
                        f"{what} has unknown operator {op!r} (expected 'inc' or 'set')"
                    )
                ops.append(VarOp(name, op, CONTENT_SHAPE.ensure_number(val, what)))

        return cls(set_flags, add_items, remove_items, tuple(ops))


# --------------------------------------------------------------------------- #
# Choices and scenes
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Choice:
    """One option presented in a scene.

    ``goto`` is the destination scene id (a self-goto re-renders the same
    scene). ``condition`` gates visibility; ``effect`` mutates state when taken;
    ``once`` removes the choice after it has been taken a single time. When a
    gated-out choice has ``locked`` text, it is shown (dimmed, unselectable) with
    that text instead of being hidden -- a hint that a path exists but is barred.
    """

    label: str
    goto: str
    effect: Effect | None = None
    condition: Condition | None = None
    once: bool = False
    locked: str | None = None

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "choice")
        CONTENT_SHAPE.check_keys(
            d, {"label", "goto", "effect", "if", "once", "locked"}, "choice"
        )
        if "label" not in d:
            raise ContentError("choice is missing required field 'label'")
        if "goto" not in d:
            raise ContentError("choice is missing required field 'goto'")
        return cls(
            label=CONTENT_SHAPE.ensure_str(d["label"], "choice 'label'"),
            goto=CONTENT_SHAPE.ensure_str(d["goto"], "choice 'goto'"),
            effect=Effect.from_dict(d["effect"]) if "effect" in d else None,
            condition=Condition.from_dict(d["if"]) if "if" in d else None,
            once=CONTENT_SHAPE.ensure_bool(d.get("once", False), "choice 'once'"),
            locked=CONTENT_SHAPE.ensure_str(d["locked"], "choice 'locked'")
            if "locked" in d
            else None,
        )


@dataclass(frozen=True)
class Scene:
    """A node in the story graph: optional art, narrative text, and choices.

    A scene whose currently-valid choice list is empty is an ending.
    """

    id: str
    text: str
    choices: tuple[Choice, ...] = ()
    art: str | None = None

    @classmethod
    def from_dict(cls, scene_id: str, raw: Any) -> Self:
        # The id is a JSON key -- in a scene file and in a bundle alike -- so it
        # reaches here unvetted, and every message below quotes it back.
        CONTENT_SHAPE.check_printable(scene_id, "scene id")
        d = CONTENT_SHAPE.ensure_dict(raw, f"scene {scene_id!r}")
        CONTENT_SHAPE.check_keys(d, {"art", "text", "choices"}, f"scene {scene_id!r}")
        if "text" not in d:
            raise ContentError(f"scene {scene_id!r} is missing required field 'text'")
        choices_raw = CONTENT_SHAPE.ensure_list(
            d.get("choices", []), f"scene {scene_id!r} 'choices'"
        )
        choices: list[Choice] = []
        for i, raw_choice in enumerate(choices_raw):
            try:
                choices.append(Choice.from_dict(raw_choice))
            except ContentError as err:
                raise ContentError(f"scene {scene_id!r} choice {i}: {err}") from err
        return cls(
            id=scene_id,
            text=CONTENT_SHAPE.ensure_str(d["text"], f"scene {scene_id!r} 'text'"),
            choices=tuple(choices),
            art=CONTENT_SHAPE.ensure_str(d["art"], f"scene {scene_id!r} 'art'")
            if "art" in d
            else None,
        )


@dataclass(frozen=True)
class AddonSpec:
    """A story's declared request for one engine addon: its name and raw options.

    Inert data, not an :class:`~nanorpg.engine.extensions.addons.Addon`: the
    ``models`` layer is the base and must not import the extensions layer. The
    composition root (the CLI) turns these specs into live addons via the
    extensions registry, which validates the name and each addon parses its own
    ``options``. ``options`` is the declaration's leftover keys, untouched here.
    """

    name: str
    options: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        """Parse one ``addons`` entry: a bare name string, or an object with a
        string ``name`` plus that addon's own options (validated later, by the
        extensions registry, since the base model knows no addon's schema)."""
        if isinstance(raw, str):
            return cls(raw)
        if not isinstance(raw, dict):
            raise ContentError("addon entry must be a name string or an object")
        name = CONTENT_SHAPE.ensure_str(raw.get("name"), "addon entry 'name'")
        return cls(name, {k: v for k, v in raw.items() if k != "name"})


@dataclass(frozen=True)
class Story:
    """A fully parsed story: metadata, the scene graph, and loaded art.

    Produced by the loader and checked by the validator before play begins.
    ``art`` maps an art id (the ``*.txt`` filename stem) to its raw text.
    ``addons`` is the story's declared engine addons (empty unless ``meta.json``
    requests any), resolved to live features by the composition root.
    """

    title: str
    start: str
    scenes: Mapping[str, Scene]
    art: Mapping[str, str]
    addons: tuple[AddonSpec, ...] = ()
