"""Typed content model for nanorpg stories.

These dataclasses are the only representation the rest of the engine sees: the
loader parses raw JSON into them, so no engine code ever pokes at raw dicts.

The content-error exceptions live here too. Every layer that touches content
(loader, validator, state) needs to raise or catch them, and putting them
beside the model keeps those modules from importing each other just for an
exception type. (A small, deliberate addition to the spec's module list.)
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, Self

from nanorpg.engine.shapes import ShapeChecker

__all__ = [
    "CHECK_MODES",
    "COMPARE_OPS",
    "CONTENT_SHAPE",
    "NUMBER_LIMIT",
    "AddonSpec",
    "Choice",
    "Condition",
    "ContentError",
    "CountCheck",
    "Effect",
    "Group",
    "InitialState",
    "Paragraph",
    "Problem",
    "Region",
    "Scene",
    "Story",
    "Term",
    "TermCase",
    "ValidationError",
    "VarCheck",
    "VarOp",
    "check_groups",
    "fill_terms",
    "parse_check",
    "parse_groups",
    "parse_order",
    "parse_refrains",
    "parse_terms",
    "term_refs",
]


@dataclass(frozen=True)
class Problem:
    """One located content problem, for a consumer that wants more than text.

    ``message`` is the same author-facing sentence the error carries. ``code``
    is a stable kebab-case kind (``invalid-content`` for anything the parsers
    reject; the validator uses ``missing-start``, ``missing-art`` and
    ``dangling-goto``). ``scene`` and ``choice`` locate it when known -- the
    choice as its 0-based authored index.
    """

    message: str
    code: str = "invalid-content"
    scene: str | None = None
    choice: int | None = None


class ContentError(Exception):
    """A story is malformed or inconsistent.

    Messages are written for the person authoring the story, not for a stack
    trace: they name the offending scene/choice/field whenever possible.
    ``problems`` breaks the message into located :class:`Problem` records; an
    error raised with a bare message carries that message as its one problem.
    """

    def __init__(self, message: str, problems: Sequence[Problem] = ()) -> None:
        super().__init__(message)
        self.problems: tuple[Problem, ...] = tuple(problems) or (Problem(message),)

    @classmethod
    def collect(cls, problems: Sequence[Problem]) -> Self:
        """One error reporting every problem in ``problems`` at once.

        A single problem keeps its own message; several are listed under a
        count, in the same shape the validator uses.
        """
        if len(problems) == 1:
            return cls(problems[0].message, problems)
        body = "\n".join(f"  - {problem.message}" for problem in problems)
        return cls(f"story content has {len(problems)} problems:\n{body}", problems)


class ValidationError(ContentError):
    """Loaded content fails graph validation (dangling links, missing art...)."""


#: Numeric comparison operators usable in a condition's ``vars`` block.
COMPARE_OPS: Final = frozenset({"eq", "ne", "lt", "lte", "gt", "gte"})

#: Mutation operators usable in an effect's ``vars`` block.
_VAR_OPS: Final = frozenset({"inc", "set"})

#: The bound on a content number's magnitude (exclusive). Below 2**52 every
#: whole number and every sum of two is exact as a float as well as an int, so
#: an int 3 and a float 3.0 can never come to behave differently -- which the
#: analysis's exact arithmetic relies on.
NUMBER_LIMIT: Final = 2.0**52

#: Shape checks for raw content JSON, reporting problems as a
#: :class:`ContentError`. Shared by every layer that parses story content --
#: the loader, the bundle importer, and an addon reading its own options.
#: Numbers must lie strictly within :data:`NUMBER_LIMIT`.
CONTENT_SHAPE: Final = ShapeChecker(ContentError, NUMBER_LIMIT)


# --------------------------------------------------------------------------- #
# Terms in prose: {name}, with {{ and }} for literal braces
# --------------------------------------------------------------------------- #

#: What a term's name may be: a word of letters, digits and underscores.
_TERM_NAME: Final = r"[A-Za-z_][A-Za-z0-9_]*"

#: A term reference or an escaped brace. Every brace in prose is one of these.
_TERM_TOKEN: Final = re.compile(r"\{\{|\}\}|\{(" + _TERM_NAME + r")\}")


def _check_template(text: str, what: str) -> str:
    """``text``, refused if a brace in it is not a term or an escaped brace."""
    rest = _TERM_TOKEN.sub("", text)
    if "{" in rest or "}" in rest:
        raise ContentError(
            f"{what} has a stray brace: a term is written {{name}} (letters, "
            "digits and _), and a literal brace is doubled: {{ or }}"
        )
    return text


def term_refs(text: str) -> tuple[str, ...]:
    """The term names ``text`` uses, in order (repeats kept)."""
    return tuple(m.group(1) for m in _TERM_TOKEN.finditer(text) if m.group(1))


def fill_terms(text: str, value: Mapping[str, str]) -> str:
    """``text`` with each ``{name}`` replaced by ``value[name]``, braces unescaped.

    ``text`` has passed the parse-time brace check and the validator's
    unknown-term check, so every reference has a value.
    """

    def one(match: re.Match[str]) -> str:
        name = match.group(1)
        return value[name] if name else match.group()[0]

    return _TERM_TOKEN.sub(one, text)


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
class CountCheck:
    """How many of some flags are set and items held, compared with numbers.

    ``"count": {"flags": ["a", "b", "c"], "gte": 2}`` passes when at least two
    of the three flags are set. The total is set flags plus held items among
    those named; ``ops`` are the var operators, every one of which must hold
    (so ``{"gte": 1, "lte": 2}`` is a range).
    """

    flags: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    ops: tuple[tuple[str, float], ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        what = "condition 'count'"
        d = CONTENT_SHAPE.ensure_dict(raw, what)
        CONTENT_SHAPE.check_keys(d, {"flags", "items", *COMPARE_OPS}, what)
        flags = CONTENT_SHAPE.ensure_str_list(d.get("flags", []), f"{what} 'flags'")
        items = CONTENT_SHAPE.ensure_str_list(d.get("items", []), f"{what} 'items'")
        if not flags and not items:
            raise ContentError(f"{what} needs 'flags' or 'items' to count")
        ops = tuple(
            (op, CONTENT_SHAPE.ensure_number(d[op], f"{what} {op!r}"))
            for op in sorted(COMPARE_OPS)
            if op in d
        )
        if not ops:
            expected = ", ".join(sorted(COMPARE_OPS))
            raise ContentError(
                f'{what} needs a comparison, e.g. "gte": 2 (one of: {expected})'
            )
        return cls(flags, items, ops)


@dataclass(frozen=True)
class Condition:
    """A choice gate. Every populated field must pass (logical AND)."""

    all_flags: tuple[str, ...] = ()
    any_flags: tuple[str, ...] = ()
    none_flags: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    var_checks: tuple[VarCheck, ...] = ()
    count: CountCheck | None = None

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "condition")
        CONTENT_SHAPE.check_keys(
            d, {"all", "any", "none", "items", "vars", "count"}, "condition"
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
                        f"(expected one of: {expected}; for a range, give two, "
                        'e.g. {"gte": 1, "lte": 3})'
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
            count=CountCheck.from_dict(d["count"]) if "count" in d else None,
        )

    def read_flags(self) -> tuple[str, ...]:
        """Every flag this condition looks at, counted ones included."""
        counted = self.count.flags if self.count is not None else ()
        return (*self.all_flags, *self.any_flags, *self.none_flags, *counted)

    def read_items(self) -> tuple[str, ...]:
        """Every item this condition looks at, counted ones included."""
        counted = self.count.items if self.count is not None else ()
        return (*self.items, *counted)

    def read_vars(self) -> tuple[str, ...]:
        """Every var this condition compares."""
        return tuple(check.name for check in self.var_checks)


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
    scene). ``condition`` (``if``) gates visibility; ``effect`` mutates state
    when taken; ``once`` removes the choice after it has been taken a single
    time. When a gated-out choice has ``locked`` text, it is shown (dimmed,
    unselectable) with that text instead of being hidden -- a hint that a path
    exists but is barred.

    ``when`` is a second gate in the same grammar that always *hides*: a choice
    is offered only when both pass, and one whose ``when`` fails is never
    teased, ``locked`` text or not. It is for a choice that should not exist
    yet (a time window), where ``if`` is for one the player has not earned.
    """

    label: str
    goto: str
    effect: Effect | None = None
    condition: Condition | None = None
    once: bool = False
    locked: str | None = None
    when: Condition | None = None

    @property
    def gates(self) -> tuple[Condition, ...]:
        """Every condition that must hold for the choice to be offered."""
        return tuple(gate for gate in (self.when, self.condition) if gate is not None)

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "choice")
        CONTENT_SHAPE.check_keys(
            d, {"label", "goto", "effect", "if", "when", "once", "locked"}, "choice"
        )
        if "label" not in d:
            raise ContentError("choice is missing required field 'label'")
        if "goto" not in d:
            raise ContentError("choice is missing required field 'goto'")
        label = CONTENT_SHAPE.ensure_str(d["label"], "choice 'label'")
        return cls(
            label=_check_template(label, "choice 'label'"),
            goto=CONTENT_SHAPE.ensure_str(d["goto"], "choice 'goto'"),
            effect=Effect.from_dict(d["effect"]) if "effect" in d else None,
            condition=Condition.from_dict(d["if"]) if "if" in d else None,
            once=CONTENT_SHAPE.ensure_bool(d.get("once", False), "choice 'once'"),
            locked=_check_template(
                CONTENT_SHAPE.ensure_str(d["locked"], "choice 'locked'"),
                "choice 'locked'",
            )
            if "locked" in d
            else None,
            when=Condition.from_dict(d["when"]) if "when" in d else None,
        )


@dataclass(frozen=True)
class Paragraph:
    """Extra scene prose, shown after the base text only while ``condition`` holds.

    Written ``{"if": {...}, "text": "..."}`` in a scene's ``paragraphs`` list.
    Purely cosmetic: it changes what the player reads, never what they can do,
    so the ``--check`` walk does not observe it.
    """

    condition: Condition
    text: str

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, "paragraph")
        CONTENT_SHAPE.check_keys(d, {"if", "text"}, "paragraph")
        if "if" not in d:
            raise ContentError(
                "paragraph is missing required field 'if' (text that always "
                "shows belongs in the scene's 'text')"
            )
        if "text" not in d:
            raise ContentError("paragraph is missing required field 'text'")
        text = CONTENT_SHAPE.ensure_str(d["text"], "paragraph 'text'")
        return cls(
            condition=Condition.from_dict(d["if"]),
            text=_check_template(text, "paragraph 'text'"),
        )


@dataclass(frozen=True)
class Region:
    """A region declared on its entry scene, for the compositional check.

    Written ``"region": {"exits": [...], "reads": {...}, "assume": {...}}`` on
    the scene where the region begins; the region's id is that scene's id.
    Its members are computed, never listed: the entry, and every scene
    reachable from it without passing an exit. ``exits`` are the scenes
    where it ends (not members). ``reads_*`` are the keys whose value on
    arrival may change what happens inside -- a contract the analysis
    checks against what the region really reads. ``assume`` (the condition
    grammar) is what holds on every arrival; it is proved at every way in,
    never trusted. ``row`` names the contract row the region belongs to
    (several regions -- a venue's beats -- may share one); it defaults to the
    region's own id. Analysis data only: play never reads it.
    """

    exits: tuple[str, ...] = ()
    reads_flags: tuple[str, ...] = ()
    reads_items: tuple[str, ...] = ()
    reads_vars: tuple[str, ...] = ()
    assume: Condition | None = None
    row: str | None = None

    @classmethod
    def from_dict(cls, raw: Any, entry: str) -> Self:
        what = f"scene {entry!r} 'region'"
        d = CONTENT_SHAPE.ensure_dict(raw, what)
        CONTENT_SHAPE.check_keys(d, {"exits", "reads", "assume", "row"}, what)
        exits = CONTENT_SHAPE.ensure_str_list(d.get("exits", []), f"{what} 'exits'")
        _no_repeats(exits, f"{what} 'exits'")
        if entry in exits:
            raise ContentError(
                f"{what} lists its own entry {entry!r} as an exit (a region "
                "begins at its entry; leave it out of 'exits')"
            )
        reads = CONTENT_SHAPE.ensure_dict(d.get("reads", {}), f"{what} 'reads'")
        CONTENT_SHAPE.check_keys(reads, {"flags", "items", "vars"}, f"{what} 'reads'")
        lists = {
            kind: CONTENT_SHAPE.ensure_str_list(
                reads.get(kind, []), f"{what} reads {kind!r}"
            )
            for kind in ("flags", "items", "vars")
        }
        for kind, names in lists.items():
            _no_repeats(names, f"{what} reads {kind!r}")
        return cls(
            exits=exits,
            reads_flags=lists["flags"],
            reads_items=lists["items"],
            reads_vars=lists["vars"],
            assume=Condition.from_dict(d["assume"]) if "assume" in d else None,
            row=CONTENT_SHAPE.ensure_str(d["row"], f"{what} 'row'")
            if "row" in d
            else None,
        )


def _no_repeats(names: Sequence[str], what: str) -> None:
    """Refuse a list that names something twice."""
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        raise ContentError(
            f"{what} lists {', '.join(map(repr, repeated))} more than once"
        )


@dataclass(frozen=True)
class Scene:
    """A node in the story graph: optional art, narrative text, and choices.

    A scene whose currently-valid choice list is empty is an ending.
    ``paragraphs`` follow ``text``, in order, each only while its condition
    holds (see :func:`~nanorpg.engine.prose.scene_text`). ``region`` marks the
    scene as the entry of a :class:`Region` (analysis data; play ignores it).
    """

    id: str
    text: str
    choices: tuple[Choice, ...] = ()
    art: str | None = None
    paragraphs: tuple[Paragraph, ...] = ()
    region: Region | None = None

    @classmethod
    def from_dict(cls, scene_id: str, raw: Any) -> Self:
        """Parse one scene, reporting every bad choice in it at once.

        Each problem is located: it carries the scene id, and the choice index
        when a choice is at fault, so a consumer can point at the spot without
        parsing the message.
        """
        # The id is a JSON key -- in a scene file and in a bundle alike -- so it
        # reaches here unvetted, and every message below quotes it back.
        CONTENT_SHAPE.check_printable(scene_id, "scene id")
        try:
            return cls._parse(scene_id, raw)
        except ContentError as err:
            raise ContentError(
                str(err),
                [
                    p if p.scene is not None else replace(p, scene=scene_id)
                    for p in err.problems
                ],
            ) from err

    @classmethod
    def _parse(cls, scene_id: str, raw: Any) -> Self:
        name = f"scene {scene_id!r}"
        d = CONTENT_SHAPE.ensure_dict(raw, name)
        CONTENT_SHAPE.check_keys(
            d, {"art", "text", "paragraphs", "choices", "region"}, name
        )
        # Each field is checked even when an earlier one failed, so one pass
        # reports a bad text and a bad choice together.
        problems: list[Problem] = []
        text = ""
        art: str | None = None
        choices: list[Choice] = []
        try:
            if "text" not in d:
                raise ContentError(f"{name} is missing required field 'text'")
            text = CONTENT_SHAPE.ensure_str(d["text"], f"{name} 'text'")
            _check_template(text, f"{name} 'text'")
        except ContentError as err:
            problems.append(Problem(str(err), scene=scene_id))
        try:
            if "art" in d:
                art = CONTENT_SHAPE.ensure_str(d["art"], f"{name} 'art'")
        except ContentError as err:
            problems.append(Problem(str(err), scene=scene_id))
        try:
            choices_raw = CONTENT_SHAPE.ensure_list(
                d.get("choices", []), f"{name} 'choices'"
            )
        except ContentError as err:
            problems.append(Problem(str(err), scene=scene_id))
            choices_raw = []
        for i, raw_choice in enumerate(choices_raw):
            try:
                choices.append(Choice.from_dict(raw_choice))
            except ContentError as err:
                message = f"{name} choice {i}: {err}"
                problems.append(Problem(message, scene=scene_id, choice=i))
        paragraphs: list[Paragraph] = []
        try:
            paragraphs_raw = CONTENT_SHAPE.ensure_list(
                d.get("paragraphs", []), f"{name} 'paragraphs'"
            )
        except ContentError as err:
            problems.append(Problem(str(err), scene=scene_id))
            paragraphs_raw = []
        for i, raw_paragraph in enumerate(paragraphs_raw):
            try:
                paragraphs.append(Paragraph.from_dict(raw_paragraph))
            except ContentError as err:
                problems.append(Problem(f"{name} paragraph {i}: {err}", scene=scene_id))
        region: Region | None = None
        try:
            if "region" in d:
                region = Region.from_dict(d["region"], scene_id)
        except ContentError as err:
            problems.append(Problem(str(err), scene=scene_id))
        if problems:
            raise ContentError.collect(problems)
        return cls(
            id=scene_id,
            text=text,
            choices=tuple(choices),
            art=art,
            paragraphs=tuple(paragraphs),
            region=region,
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
            # Vetted like any other content string: an unknown name is quoted
            # back in the registry's error message.
            return cls(CONTENT_SHAPE.ensure_str(raw, "addon name"))
        if not isinstance(raw, dict):
            raise ContentError("addon entry must be a name string or an object")
        name = CONTENT_SHAPE.ensure_str(raw.get("name"), "addon entry 'name'")
        return cls(name, {k: v for k, v in raw.items() if k != "name"})


@dataclass(frozen=True)
class InitialState:
    """What the player starts a story with: flags set, items held, var values.

    Declared in ``meta.json`` as ``"initial"``; empty by default, which is the
    engine's historical start (nothing set, every var reading 0). Every fresh
    state -- a new game, ``reset``, the ``--check`` walk -- is built from it by
    :func:`~nanorpg.engine.state.start_state`, so they cannot disagree.
    """

    flags: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    vars: tuple[tuple[str, float], ...] = ()

    @classmethod
    def from_dict(cls, raw: Any, what: str = "meta.json 'initial'") -> Self:
        d = CONTENT_SHAPE.ensure_dict(raw, what)
        CONTENT_SHAPE.check_keys(d, {"flags", "items", "vars"}, what)
        flags = CONTENT_SHAPE.ensure_str_list(d.get("flags", []), f"{what} 'flags'")
        items = CONTENT_SHAPE.ensure_str_list(d.get("items", []), f"{what} 'items'")
        for kind, names in (("flags", flags), ("items", items)):
            repeated = sorted({name for name in names if names.count(name) > 1})
            if repeated:
                raise ContentError(
                    f"{what} '{kind}' lists {', '.join(map(repr, repeated))} "
                    "more than once"
                )
        raw_vars = CONTENT_SHAPE.ensure_dict(d.get("vars", {}), f"{what} 'vars'")
        values: list[tuple[str, float]] = []
        for name, value in raw_vars.items():
            CONTENT_SHAPE.check_printable(name, f"{what} var name")
            values.append(
                (name, CONTENT_SHAPE.ensure_number(value, f"{what} var {name!r}"))
            )
        return cls(flags, items, tuple(values))

    def names(self) -> set[str]:
        """Every name declared here, of any kind (for clash checks)."""
        return {*self.flags, *self.items, *(name for name, _value in self.vars)}

    def to_dict(self) -> dict[str, Any]:
        """The ``meta.json`` shape, leaving out what is empty."""
        out: dict[str, Any] = {}
        if self.flags:
            out["flags"] = list(self.flags)
        if self.items:
            out["items"] = list(self.items)
        if self.vars:
            out["vars"] = dict(self.vars)
        return out


@dataclass(frozen=True)
class TermCase:
    """One case of a term: its ``text`` applies while ``condition`` holds."""

    condition: Condition
    text: str


@dataclass(frozen=True)
class Term:
    """A word in prose that depends on state, written ``{name}`` in text.

    Declared in ``meta.json``'s ``terms``: ``{"cases": [{"if": {...}, "text":
    "..."}, ...], "else": "..."}``. The first case whose condition holds gives
    the text; ``else`` when none does. Scene text, paragraphs, choice labels
    and ``locked`` text may use it. A term's own text is plain -- no braces,
    so no term inside a term.
    """

    name: str
    cases: tuple[TermCase, ...]
    default: str

    @classmethod
    def from_dict(cls, name: str, raw: Any, where: str = "meta.json") -> Self:
        CONTENT_SHAPE.check_printable(name, f"{where} term name")
        if re.fullmatch(_TERM_NAME, name) is None:
            raise ContentError(
                f"{where} term name {name!r} must be one word: letters, digits "
                "and _, not starting with a digit"
            )
        what = f"{where} term {name!r}"
        d = CONTENT_SHAPE.ensure_dict(raw, what)
        CONTENT_SHAPE.check_keys(d, {"cases", "else"}, what)
        if "else" not in d:
            raise ContentError(
                f"{what} is missing required field 'else' (the text when no case holds)"
            )
        raw_cases = CONTENT_SHAPE.ensure_list(d.get("cases", []), f"{what} 'cases'")
        cases: list[TermCase] = []
        for i, raw_case in enumerate(raw_cases):
            where_case = f"{what} case {i}"
            case = CONTENT_SHAPE.ensure_dict(raw_case, where_case)
            CONTENT_SHAPE.check_keys(case, {"if", "text"}, where_case)
            for key in ("if", "text"):
                if key not in case:
                    raise ContentError(
                        f"{where_case} is missing required field {key!r}"
                    )
            text = _plain(case["text"], f"{where_case} 'text'")
            cases.append(TermCase(Condition.from_dict(case["if"]), text))
        return cls(name, tuple(cases), _plain(d["else"], f"{what} 'else'"))


def _plain(value: Any, what: str) -> str:
    """A term's text: a printable string with no braces at all."""
    text = CONTENT_SHAPE.ensure_str(value, what)
    if "{" in text or "}" in text:
        raise ContentError(f"{what} cannot contain a brace (no term inside a term)")
    return text


def parse_terms(raw: Any, where: str = "meta.json") -> tuple[Term, ...]:
    """A ``terms`` block: an object mapping each term name to its cases."""
    block = CONTENT_SHAPE.ensure_dict(raw, f"{where} 'terms'")
    return tuple(Term.from_dict(name, body, where) for name, body in block.items())


@dataclass(frozen=True)
class Group:
    """A named set of flags and items of which at most one is ever set or held.

    Declared in ``meta.json``'s ``groups``: ``{"spouse": {"flags": [...]}}``.
    With ``exactly_one``, exactly one member is set or held at all times. A
    group is an invariant the analysis relies on, not a rule the engine
    enforces: the ``group-broken`` check proves it holds (by induction over
    the starting state and every effect), and the walk-free checks use
    it to rule out states play cannot reach. Play never reads it.
    """

    name: str
    flags: tuple[str, ...] = ()
    items: tuple[str, ...] = ()
    exactly_one: bool = False

    @classmethod
    def from_dict(cls, name: str, raw: Any, where: str = "meta.json") -> Self:
        CONTENT_SHAPE.check_printable(name, f"{where} group name")
        what = f"{where} group {name!r}"
        d = CONTENT_SHAPE.ensure_dict(raw, what)
        CONTENT_SHAPE.check_keys(d, {"flags", "items", "exactly_one"}, what)
        flags = CONTENT_SHAPE.ensure_str_list(d.get("flags", []), f"{what} 'flags'")
        items = CONTENT_SHAPE.ensure_str_list(d.get("items", []), f"{what} 'items'")
        for kind, names in (("flags", flags), ("items", items)):
            repeated = sorted({n for n in names if names.count(n) > 1})
            if repeated:
                raise ContentError(
                    f"{what} '{kind}' lists {', '.join(map(repr, repeated))} "
                    "more than once"
                )
        if len(flags) + len(items) < 2:
            raise ContentError(
                f"{what} needs at least two members across 'flags' and 'items' "
                "(a group says at most one of them is ever set)"
            )
        exactly_one = CONTENT_SHAPE.ensure_bool(
            d.get("exactly_one", False), f"{what} 'exactly_one'"
        )
        return cls(name, flags, items, exactly_one)

    def to_dict(self) -> dict[str, Any]:
        """The ``meta.json`` shape, leaving out what is empty or default."""
        out: dict[str, Any] = {}
        if self.flags:
            out["flags"] = list(self.flags)
        if self.items:
            out["items"] = list(self.items)
        if self.exactly_one:
            out["exactly_one"] = True
        return out


def check_groups(groups: Sequence[Group], where: str = "meta.json") -> None:
    """Refuse a flag or item that two groups both claim.

    Run on a story's own groups and again on an expansion's merged ones.
    """
    owner: dict[tuple[str, str], str] = {}
    for group in groups:
        members = [("flag", n) for n in group.flags] + [
            ("item", n) for n in group.items
        ]
        for kind, name in members:
            first = owner.setdefault((kind, name), group.name)
            if first != group.name:
                raise ContentError(
                    f"{where} groups {first!r} and {group.name!r} both list "
                    f"{kind} {name!r}; a {kind} may belong to one group only"
                )


def parse_groups(raw: Any, where: str = "meta.json") -> tuple[Group, ...]:
    """A ``groups`` block: an object mapping each group name to its members."""
    block = CONTENT_SHAPE.ensure_dict(raw, f"{where} 'groups'")
    groups = tuple(Group.from_dict(name, body, where) for name, body in block.items())
    check_groups(groups, where)
    return groups


#: How ``--check`` proves a story, as ``meta.json``'s ``check`` names it.
#: ``whole`` walks every reachable state; ``regions`` proves the story piece by
#: piece (see ``docs/design/compositional-check.md``), for a story too large to
#: walk whole.
CHECK_MODES: Final = ("whole", "regions")


def parse_check(raw: Any, where: str = "meta.json") -> str:
    """A ``check`` mode: one of :data:`CHECK_MODES`."""
    mode = CONTENT_SHAPE.ensure_str(raw, f"{where} 'check'")
    if mode not in CHECK_MODES:
        raise ContentError(
            f'{where} \'check\' must be "whole" or "regions" (got {mode!r})'
        )
    return mode


def parse_refrains(raw: Any, where: str = "meta.json") -> tuple[str, ...]:
    """A story's ``refrains``: prose it repeats on purpose.

    Analysis data only: the repeated-prose lint leaves these passages out
    (see :mod:`~nanorpg.engine.analysis.echoes`); play never reads them.
    """
    what = f"{where} 'refrains'"
    refrains = CONTENT_SHAPE.ensure_str_list(raw, what)
    for refrain in refrains:
        if not refrain.strip():
            raise ContentError(f"{what} has an empty refrain (write the words)")
    _no_repeats(refrains, what)
    return refrains


def parse_order(raw: Any, where: str = "meta.json") -> int:
    """A story's ``order``: where the launcher lists it, lowest first.

    Presentation only: the launcher and ``--list`` sort by it (stories that
    declare none follow, by directory name); play and the checks never read it.
    """
    what = f"{where} 'order'"
    value = CONTENT_SHAPE.ensure_number(raw, what)
    if not isinstance(value, int) or value < 1:
        raise ContentError(
            f"{what} must be a whole number from 1 up (got {value!r}); "
            "1 is listed first"
        )
    return value


@dataclass(frozen=True)
class Story:
    """A fully parsed story: metadata, the scene graph, and loaded art.

    Produced by the loader and checked by the validator before play begins.
    ``art`` maps an art id (the ``*.txt`` filename stem) to its raw text.
    ``addons`` is the story's declared engine addons (empty unless ``meta.json``
    requests any), resolved to live features by the composition root.
    ``initial`` is what the player starts with (nothing, unless declared).
    ``terms`` are the story's declared words in prose (see :class:`Term`).
    ``groups`` are its declared exclusive groups (see :class:`Group`), and
    ``check`` how ``--check`` proves it (one of :data:`CHECK_MODES`), and
    ``refrains`` the prose it repeats on purpose: data for the analysis
    only, never read by play. ``order`` places it in the launcher's list
    (``None``: after every story that declares one).
    """

    title: str
    start: str
    scenes: Mapping[str, Scene]
    art: Mapping[str, str]
    addons: tuple[AddonSpec, ...] = ()
    initial: InitialState = InitialState()
    terms: tuple[Term, ...] = ()
    groups: tuple[Group, ...] = ()
    check: str = "whole"
    refrains: tuple[str, ...] = ()
    order: int | None = None
