"""Load a story directory into a typed :class:`Story`.

A story directory follows this convention:

    <story>/
    ├─ meta.json      { "title": ..., "start": "<scene id>" }
    ├─ scenes/        one or more *.json files, merged into one scene map
    └─ art/           <art_id>.txt raw ASCII art (optional)

The loader only parses and merges; graph validation lives in ``validator``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, NamedTuple

from nanorpg.engine.models import (
    CONTENT_SHAPE,
    AddonSpec,
    ContentError,
    Group,
    InitialState,
    Problem,
    Region,
    Scene,
    Story,
    Term,
    check_groups,
    parse_check,
    parse_groups,
    parse_order,
    parse_refrains,
    parse_terms,
)


def bundled_stories_path() -> Path:
    """Return the directory that holds the stories shipped in the package."""
    # For on-disk installs (editable or wheel), package resources resolve to a
    # real path. nanorpg ships unzipped, so this is always a directory.
    return Path(str(resources.files("nanorpg").joinpath("content")))


def bundled_demo_path() -> Path:
    """Return the filesystem path to the demo story shipped in the package."""
    return bundled_stories_path() / "demo"


def discover_stories(root: Path | None = None) -> list[Path]:
    """Return the bundled story directories in launcher order.

    A story directory is any immediate child of ``root`` (the bundled content
    directory by default) that contains a ``meta.json``. Stories that declare
    an ``order`` come first, lowest first; the rest follow; ties go by
    directory name. Discovery reads only ``meta.json`` -- never the scenes --
    so a malformed story still appears here (unordered, if its ``meta.json``
    is the broken part) and fails later, loudly, on load.
    """
    base = bundled_stories_path() if root is None else root
    if not base.is_dir():
        return []
    found = [
        child
        for child in base.iterdir()
        if child.is_dir() and (child / "meta.json").is_file()
    ]
    orders = {child: _meta_or_none(child) for child in found}

    def key(child: Path) -> tuple[bool, int, str]:
        meta = orders[child]
        order = None if meta is None else meta.order
        return (order is None, order or 0, child.name)

    return sorted(found, key=key)


def story_title(path: Path) -> str:
    """Best-effort display title for a story dir; falls back to its name.

    Used by the launcher to label stories without committing to a full load;
    a broken ``meta.json`` degrades to the directory name rather than raising.
    """
    meta = _meta_or_none(path)
    return path.name if meta is None else meta.title


def _meta_or_none(path: Path) -> _Meta | None:
    """The story's parsed ``meta.json``, or ``None`` if it does not parse."""
    try:
        return _load_meta(path / "meta.json")
    except ContentError:
        return None


def load_story(path: Path) -> Story:
    """Parse the story directory at ``path`` into a :class:`Story`.

    Raises :class:`ContentError` with a human-readable message on any malformed
    or missing piece of content.
    """
    if not path.is_dir():
        raise ContentError(f"story directory not found: {path}")
    meta = _load_meta(path / "meta.json")
    scenes = _load_scenes(path / "scenes")
    art = _load_art(path / "art")
    return Story(
        title=meta.title,
        start=meta.start,
        scenes=scenes,
        art=art,
        addons=meta.addons,
        initial=meta.initial,
        terms=meta.terms,
        groups=meta.groups,
        check=meta.check,
        refrains=meta.refrains,
        order=meta.order,
    )


@dataclass(frozen=True)
class StorySource:
    """One way to turn a path into a :class:`Story`.

    ``detect`` decides whether ``load`` applies to a path. Sources let new story
    formats (e.g. a single-file bundle) plug into :func:`load_any` without the
    core loader knowing about them; the format module contributes a source and
    the caller composes it in.
    """

    name: str
    detect: Callable[[Path], bool]
    load: Callable[[Path], Story]


#: The built-in source: a story directory (``meta.json`` + ``scenes/`` + ``art/``).
DIRECTORY_SOURCE = StorySource("directory", Path.is_dir, load_story)


def load_any(
    path: Path, *, sources: Sequence[StorySource] = (DIRECTORY_SOURCE,)
) -> Story:
    """Load ``path`` with the first ``source`` that recognizes it.

    Defaults to directory loading only; pass extra ``sources`` (such as the
    bundle source) to accept other formats. Raises :class:`ContentError` when no
    source applies.
    """
    for source in sources:
        if source.detect(path):
            return source.load(path)
    raise ContentError(f"not a story directory or a recognized story file: {path}")


def _merge_scene(base: Scene, overlay: Scene) -> Scene:
    """Patch ``base`` with ``overlay``: append choices, optionally replace text/art.

    The overlay's choices are *appended* to the base's, so base choice indices --
    and the ``once`` keys (``scene_id#index``) built from them -- stay stable. The
    overlay's ``text`` replaces the base's only when non-empty, and its ``art``
    only when set; so a pure ``{"text": "", "choices": [...]}`` patch grafts a
    branch onto a base scene without disturbing its prose or art.

    Paragraphs follow choices: the overlay's are appended after the base's, so
    a pack can add a reaction to its own state without touching the base's
    lines. They survive a replaced ``text`` too -- a pack that rewrites the
    text owns keeping the base's paragraphs reading well after it.

    A ``region`` is widened, never narrowed (see :func:`_merge_region`).
    """
    return Scene(
        id=base.id,
        text=overlay.text or base.text,
        choices=base.choices + overlay.choices,
        art=overlay.art if overlay.art is not None else base.art,
        paragraphs=base.paragraphs + overlay.paragraphs,
        region=_merge_region(base.id, base.region, overlay.region),
    )


def _merge_region(
    scene_id: str, base: Region | None, overlay: Region | None
) -> Region | None:
    """A base scene's region with a pack's declaration on the same scene.

    A pack may turn a base scene into an entry, or widen a base region --
    more exits, more reads (unioned, base first) -- because its own choices
    may leave or read where the base's did not. It may not add an
    ``assume`` to a region the base declares: that would narrow where the
    region starts, which is the base's contract with every scene leading in.
    """
    if base is None or overlay is None:
        return base or overlay
    if overlay.assume is not None:
        raise ContentError(
            f"expansion adds an 'assume' to region {scene_id!r}, which the base "
            "story declares (a pack may add exits and reads to a region, never "
            "narrow where it starts)"
        )
    if overlay.row is not None and overlay.row != base.row:
        raise ContentError(
            f"expansion moves region {scene_id!r} to contract row "
            f"{overlay.row!r} (a pack may not change the base's contract rows)"
        )

    def union(a: tuple[str, ...], b: tuple[str, ...]) -> tuple[str, ...]:
        return a + tuple(name for name in b if name not in a)

    return Region(
        exits=union(base.exits, overlay.exits),
        reads_flags=union(base.reads_flags, overlay.reads_flags),
        reads_items=union(base.reads_items, overlay.reads_items),
        reads_vars=union(base.reads_vars, overlay.reads_vars),
        assume=base.assume,
        row=base.row,
    )


def merge_stories(base: Story, *overlays: Story) -> Story:
    """Layer expansion ``overlays`` onto ``base`` into one composed story (a fold).

    Each overlay is applied in turn with append-only overlay semantics:

    - a scene id new to the accumulator is added;
    - a scene id already present is patched via :func:`_merge_scene` (choices
      and paragraphs appended, text/art replaced only if the overlay sets them).

    Art ids are unioned; an overlay reusing an art id already provided by an
    earlier layer is a :class:`ContentError` (ids must be unique across the base
    and its expansions). The base owns ``title`` and ``start``; an overlay's are
    ignored, and so are its ``check`` mode (a pack must not change how the
    base is proved) and its launcher ``order``. Declared ``addons`` are
    unioned, base first and deduplicated by name (so the base's options for a
    shared addon win). An overlay's ``initial`` state may add flags, items and
    vars of its own, but naming one an earlier layer already declares is a
    :class:`ContentError` -- a pack adds starting state, it never changes the
    base's. ``terms`` follow the same rule: a pack
    may declare new terms (and use the base's), but redeclaring one is an
    error. The merged story is validated by the caller exactly like any other,
    so cross-layer dangling links -- and unknown terms -- are caught for free.

    ``groups`` (exclusive groups) are append-only too: a group with a new name
    is added; one the base already declares gains the overlay's new members
    (a pack may add a fifth spouse, never remove one), and the two must agree
    on ``exactly_one``. No flag or item may end up in two groups.
    ``refrains`` are unioned, base first.
    """
    scenes = dict(base.scenes)
    art = dict(base.art)
    addons = list(base.addons)
    seen_addon = {spec.name for spec in base.addons}
    initial = base.initial
    terms: list[Term] = list(base.terms)
    groups: dict[str, Group] = {group.name: group for group in base.groups}
    refrains = list(base.refrains)
    for overlay in overlays:
        refrains.extend(overlay.refrains)
        clash = sorted(initial.names() & overlay.initial.names())
        if clash:
            raise ContentError(
                f"expansion redeclares the starting state of "
                f"{', '.join(map(repr, clash))} (a pack may add initial flags, "
                "items and vars, but not change the base story's)"
            )
        initial = InitialState(
            flags=initial.flags + overlay.initial.flags,
            items=initial.items + overlay.initial.items,
            vars=initial.vars + overlay.initial.vars,
        )
        taken = {term.name for term in terms}
        redeclared = [term.name for term in overlay.terms if term.name in taken]
        if redeclared:
            raise ContentError(
                f"expansion redeclares term(s) {', '.join(map(repr, redeclared))} "
                "(a pack may add terms and use the base's, but not change them)"
            )
        terms.extend(overlay.terms)
        for group in overlay.groups:
            groups[group.name] = _merge_group(groups.get(group.name), group)
        for scene_id, scene in overlay.scenes.items():
            scenes[scene_id] = (
                _merge_scene(scenes[scene_id], scene) if scene_id in scenes else scene
            )
        for art_id, text in overlay.art.items():
            if art_id in art:
                raise ContentError(
                    f"expansion redefines art {art_id!r} (art ids must be unique "
                    "across the base story and its expansions)"
                )
            art[art_id] = text
        for spec in overlay.addons:
            if spec.name not in seen_addon:
                seen_addon.add(spec.name)
                addons.append(spec)
    return Story(
        title=base.title,
        start=base.start,
        scenes=scenes,
        art=art,
        addons=tuple(addons),
        initial=initial,
        terms=tuple(terms),
        groups=_checked_groups(groups.values()),
        check=base.check,
        refrains=tuple(dict.fromkeys(refrains)),
        order=base.order,
    )


def _merge_group(base: Group | None, overlay: Group) -> Group:
    """``overlay``'s group folded into the base's of the same name, if any."""
    if base is None:
        return overlay
    if base.exactly_one != overlay.exactly_one:
        raise ContentError(
            f"expansion redeclares group {overlay.name!r} with a different "
            "'exactly_one' (a pack may add members to a group, not change it)"
        )
    return Group(
        base.name,
        base.flags + tuple(f for f in overlay.flags if f not in base.flags),
        base.items + tuple(i for i in overlay.items if i not in base.items),
        base.exactly_one,
    )


def _checked_groups(groups: Iterable[Group]) -> tuple[Group, ...]:
    """The merged groups, refused if a pack put one name in two of them."""
    merged = tuple(groups)
    check_groups(merged, "the merged story's")
    return merged


def _read_json(path: Path) -> Any:
    try:
        text = _read_utf8(path)
    except FileNotFoundError as err:
        raise ContentError(f"{path.name} not found in {path.parent}") from err
    try:
        # The hook refuses a repeated key rather than letting json.loads keep
        # the last one and silently drop the scene (or field) written first.
        return json.loads(
            text, object_pairs_hook=CONTENT_SHAPE.duplicate_key_hook(path.name)
        )
    # JSONDecodeError is a ValueError; deeply nested JSON raises RecursionError.
    # ContentError is neither, so the hook's message passes through unwrapped.
    except (ValueError, RecursionError) as err:
        raise ContentError(f"{path.name}: invalid JSON ({err})") from err


def _read_utf8(path: Path) -> str:
    """Read a content file, reporting non-UTF-8 bytes as a content error.

    ``UnicodeDecodeError`` is a ``ValueError``, not an ``OSError``, so it would
    otherwise escape as a traceback on the untrusted-content path.
    """
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as err:
        raise ContentError(f"{path.name} is not valid UTF-8 text ({err})") from err
    except FileNotFoundError:
        raise
    # A directory named like a content file, or a file the process may not
    # read, is a broken story rather than a crash.
    except OSError as err:
        reason = err.strerror or str(err)
        raise ContentError(
            f"could not read {path.name} in {path.parent}: {reason}"
        ) from err


class _Meta(NamedTuple):
    """Everything ``meta.json`` declares, parsed."""

    title: str
    start: str
    addons: tuple[AddonSpec, ...]
    initial: InitialState
    terms: tuple[Term, ...]
    groups: tuple[Group, ...]
    check: str
    refrains: tuple[str, ...]
    order: int | None


def _load_meta(path: Path) -> _Meta:
    data = CONTENT_SHAPE.ensure_dict(_read_json(path), "meta.json")
    CONTENT_SHAPE.check_keys(
        data,
        {
            "title",
            "start",
            "addons",
            "initial",
            "terms",
            "groups",
            "check",
            "refrains",
            "order",
        },
        "meta.json",
    )
    return _Meta(
        title=CONTENT_SHAPE.ensure_str(data.get("title"), "meta.json 'title'"),
        start=CONTENT_SHAPE.ensure_str(data.get("start"), "meta.json 'start'"),
        addons=_parse_addons(data.get("addons", [])),
        initial=InitialState.from_dict(data.get("initial", {})),
        terms=parse_terms(data.get("terms", {})),
        groups=parse_groups(data.get("groups", {})),
        check=parse_check(data.get("check", "whole")),
        refrains=parse_refrains(data.get("refrains", [])),
        order=None if "order" not in data else parse_order(data["order"]),
    )


def _parse_addons(value: Any) -> tuple[AddonSpec, ...]:
    """Parse meta.json's ``addons`` list into specs (no registry lookup here).

    Each entry is shaped by :meth:`AddonSpec.from_dict`; names are resolved and
    options validated later, by the extensions registry. The loader only shapes
    the declaration.
    """
    entries = CONTENT_SHAPE.ensure_list(value, "meta.json 'addons'")
    return tuple(AddonSpec.from_dict(entry) for entry in entries)


def _load_scenes(scenes_dir: Path) -> dict[str, Scene]:
    if not scenes_dir.is_dir():
        raise ContentError(f"scenes directory not found: {scenes_dir}")
    # A directory that happens to be named *.json is not a scene file.
    files = sorted(file for file in scenes_dir.glob("*.json") if file.is_file())
    if not files:
        raise ContentError(f"no scene files (*.json) found in {scenes_dir}")

    # Every file and every scene is parsed even after one fails, so an author
    # (or an agent) sees all of a story's content problems in one pass rather
    # than fixing them one reload at a time.
    scenes: dict[str, Scene] = {}
    origin: dict[str, str] = {}  # scene id -> file that first defined it
    problems: list[Problem] = []
    for file in files:
        try:
            data = CONTENT_SHAPE.ensure_dict(
                _read_json(file), f"{file.name} (a map of scene id -> scene)"
            )
        except ContentError as err:
            problems.extend(err.problems)
            continue
        for scene_id, raw in data.items():
            if scene_id in origin:
                problems.append(
                    Problem(
                        f"duplicate scene id {scene_id!r} in {file.name!r} "
                        f"(already defined in {origin[scene_id]!r})",
                        code="duplicate-scene",
                        scene=scene_id,
                    )
                )
                continue
            origin[scene_id] = file.name
            try:
                scenes[scene_id] = Scene.from_dict(scene_id, raw)
            except ContentError as err:
                problems.extend(err.problems)
    if problems:
        raise ContentError.collect(problems)
    return scenes


def _load_art(art_dir: Path) -> dict[str, str]:
    art: dict[str, str] = {}
    if not art_dir.is_dir():
        return art
    for file in sorted(f for f in art_dir.glob("*.txt") if f.is_file()):
        # Drop only the trailing newline(s); interior spacing is significant.
        text = _read_utf8(file).rstrip("\n")
        # Art is written to the terminal verbatim, at column 0, so it is the
        # softest target for a smuggled escape sequence.
        CONTENT_SHAPE.check_printable(text, f"art file {file.name}")
        art[file.stem] = text
    return art
