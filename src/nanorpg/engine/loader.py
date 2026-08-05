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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from nanorpg.engine.models import (
    CONTENT_SHAPE,
    AddonSpec,
    ContentError,
    Scene,
    Story,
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
    """Return the bundled story directories, sorted by directory name.

    A story directory is any immediate child of ``root`` (the bundled content
    directory by default) that contains a ``meta.json``. Discovery only stats
    the filesystem -- it never parses or runs content -- so a malformed story
    still appears here and fails later, loudly, on load.
    """
    base = bundled_stories_path() if root is None else root
    if not base.is_dir():
        return []
    return [
        child
        for child in sorted(base.iterdir())
        if child.is_dir() and (child / "meta.json").is_file()
    ]


def story_title(path: Path) -> str:
    """Best-effort display title for a story dir; falls back to its name.

    Used by the launcher to label stories without committing to a full load;
    a broken ``meta.json`` degrades to the directory name rather than raising.
    """
    try:
        meta = _load_meta(path / "meta.json")
    except ContentError:
        return path.name
    return meta[0]


def load_story(path: Path) -> Story:
    """Parse the story directory at ``path`` into a :class:`Story`.

    Raises :class:`ContentError` with a human-readable message on any malformed
    or missing piece of content.
    """
    if not path.is_dir():
        raise ContentError(f"story directory not found: {path}")
    title, start, addons = _load_meta(path / "meta.json")
    scenes = _load_scenes(path / "scenes")
    art = _load_art(path / "art")
    return Story(title=title, start=start, scenes=scenes, art=art, addons=addons)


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
    """
    return Scene(
        id=base.id,
        text=overlay.text or base.text,
        choices=base.choices + overlay.choices,
        art=overlay.art if overlay.art is not None else base.art,
    )


def merge_stories(base: Story, *overlays: Story) -> Story:
    """Layer expansion ``overlays`` onto ``base`` into one composed story (a fold).

    Each overlay is applied in turn with append-only overlay semantics:

    - a scene id new to the accumulator is added;
    - a scene id already present is patched via :func:`_merge_scene` (choices
      appended, text/art replaced only if the overlay sets them).

    Art ids are unioned; an overlay reusing an art id already provided by an
    earlier layer is a :class:`ContentError` (ids must be unique across the base
    and its expansions). The base owns ``title`` and ``start``; an overlay's are
    ignored. Declared ``addons`` are unioned, base first and deduplicated by name
    (so the base's options for a shared addon win). The merged story is validated
    by the caller exactly like any other, so cross-layer dangling links are caught
    for free.
    """
    scenes = dict(base.scenes)
    art = dict(base.art)
    addons = list(base.addons)
    seen_addon = {spec.name for spec in base.addons}
    for overlay in overlays:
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
    )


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


def _load_meta(path: Path) -> tuple[str, str, tuple[AddonSpec, ...]]:
    data = CONTENT_SHAPE.ensure_dict(_read_json(path), "meta.json")
    CONTENT_SHAPE.check_keys(data, {"title", "start", "addons"}, "meta.json")
    title = CONTENT_SHAPE.ensure_str(data.get("title"), "meta.json 'title'")
    start = CONTENT_SHAPE.ensure_str(data.get("start"), "meta.json 'start'")
    return title, start, _parse_addons(data.get("addons", []))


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
    files = sorted(scenes_dir.glob("*.json"))
    if not files:
        raise ContentError(f"no scene files (*.json) found in {scenes_dir}")

    scenes: dict[str, Scene] = {}
    origin: dict[str, str] = {}  # scene id -> file that first defined it
    for file in files:
        data = CONTENT_SHAPE.ensure_dict(
            _read_json(file), f"{file.name} (a map of scene id -> scene)"
        )
        for scene_id, raw in data.items():
            if scene_id in scenes:
                raise ContentError(
                    f"duplicate scene id {scene_id!r} in {file.name!r} "
                    f"(already defined in {origin[scene_id]!r})"
                )
            scenes[scene_id] = Scene.from_dict(scene_id, raw)
            origin[scene_id] = file.name
    return scenes


def _load_art(art_dir: Path) -> dict[str, str]:
    art: dict[str, str] = {}
    if not art_dir.is_dir():
        return art
    for file in sorted(art_dir.glob("*.txt")):
        # Drop only the trailing newline(s); interior spacing is significant.
        text = _read_utf8(file).rstrip("\n")
        # Art is written to the terminal verbatim, at column 0, so it is the
        # softest target for a smuggled escape sequence.
        CONTENT_SHAPE.check_printable(text, f"art file {file.name}")
        art[file.stem] = text
    return art
