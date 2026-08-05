"""Single-file story bundles: pack a story into one portable ``.nanostory``.

A story normally lives as a directory (``meta.json`` + ``scenes/`` + ``art/``).
This module bundles that into one versioned JSON file so a story is easy to share
and archive, and loads it back into a playable :class:`Story`. It is an opt-in
*plugin*: it contributes a :class:`StorySource` for :func:`load_any`, and the
core loader and play loop never import it.

Serialization goes through the typed model (the inverse of the ``from_dict``
parsers), not by repacking raw files, so the round-trip is exact and testable:
``parse_bundle(bundle_story(story)) == story``. Import reuses the model parsers,
so malformed content fails with the same author-facing messages as the loader.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nanorpg.engine.loader import StorySource
from nanorpg.engine.models import (
    CONTENT_SHAPE,
    AddonSpec,
    Choice,
    Condition,
    ContentError,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)

__all__ = [
    "BUNDLE_SOURCE",
    "BUNDLE_SUFFIX",
    "BUNDLE_VERSION",
    "bundle_story",
    "is_bundle_path",
    "parse_bundle",
    "read_bundle",
    "write_bundle",
]

#: Bumped if the on-disk bundle shape ever changes (mirrors save.py's versioning).
BUNDLE_VERSION = 1

#: The conventional extension for a single-file story.
BUNDLE_SUFFIX = ".nanostory"


# --------------------------------------------------------------------------- #
# Serialize a typed Story back to the JSON shape the model parsers accept.
# --------------------------------------------------------------------------- #


def _group_vars(items: tuple[VarCheck | VarOp, ...]) -> dict[str, dict[str, float]]:
    """Regroup per-(name, op) checks/ops into ``{name: {op: value}}``.

    The parsers read one var name (with all its operators) at a time, so the
    items for a name arrive contiguously; grouping in encounter order reproduces
    the original tuple order on a re-parse.
    """
    grouped: dict[str, dict[str, float]] = {}
    for item in items:
        grouped.setdefault(item.name, {})[item.op] = item.value
    return grouped


def _condition_to_dict(condition: Condition) -> dict[str, Any]:
    d: dict[str, Any] = {}
    if condition.all_flags:
        d["all"] = list(condition.all_flags)
    if condition.any_flags:
        d["any"] = list(condition.any_flags)
    if condition.none_flags:
        d["none"] = list(condition.none_flags)
    if condition.items:
        d["items"] = list(condition.items)
    if condition.var_checks:
        d["vars"] = _group_vars(condition.var_checks)
    return d


def _effect_to_dict(effect: Effect) -> dict[str, Any]:
    d: dict[str, Any] = {}
    if effect.set_flags:
        d["flags"] = dict(effect.set_flags)
    items: dict[str, Any] = {}
    if effect.add_items:
        items["add"] = list(effect.add_items)
    if effect.remove_items:
        items["remove"] = list(effect.remove_items)
    if items:
        d["items"] = items
    if effect.var_ops:
        d["vars"] = _group_vars(effect.var_ops)
    return d


def _choice_to_dict(choice: Choice) -> dict[str, Any]:
    d: dict[str, Any] = {"label": choice.label, "goto": choice.goto}
    if choice.effect is not None:
        d["effect"] = _effect_to_dict(choice.effect)
    if choice.condition is not None:
        d["if"] = _condition_to_dict(choice.condition)
    if choice.once:
        d["once"] = True
    if choice.locked is not None:
        d["locked"] = choice.locked
    return d


def _scene_to_dict(scene: Scene) -> dict[str, Any]:
    d: dict[str, Any] = {"text": scene.text}
    if scene.choices:
        d["choices"] = [_choice_to_dict(choice) for choice in scene.choices]
    if scene.art is not None:
        d["art"] = scene.art
    return d


def _addon_to_json(spec: AddonSpec) -> Any:
    """Serialize a spec to its meta.json form: a bare name, or a name+options object.

    A no-option spec round-trips as the compact string form, mirroring how a story
    author would write it and keeping ``parse_bundle(bundle_story(s)) == s`` exact.
    """
    if not spec.options:
        return spec.name
    return {"name": spec.name, **spec.options}


def bundle_story(story: Story) -> dict[str, Any]:
    """Serialize ``story`` to the bundle's JSON-ready dict shape."""
    bundle: dict[str, Any] = {
        "nanorpg_story": BUNDLE_VERSION,
        "title": story.title,
        "start": story.start,
        "scenes": {sid: _scene_to_dict(scene) for sid, scene in story.scenes.items()},
        "art": dict(story.art),
    }
    if story.addons:
        bundle["addons"] = [_addon_to_json(spec) for spec in story.addons]
    return bundle


# --------------------------------------------------------------------------- #
# Parse a bundle back into a Story (reusing the model parsers for the scenes).
# --------------------------------------------------------------------------- #


def parse_bundle(data: Any) -> Story:
    """Rebuild a :class:`Story` from a bundle dict, validating its envelope.

    Raises :class:`ContentError` on a malformed envelope or scene, naming the
    offending piece for the author.
    """
    envelope = CONTENT_SHAPE.ensure_dict(data, "story bundle")
    version = envelope.get("nanorpg_story")
    if version != BUNDLE_VERSION:
        raise ContentError(
            f"unsupported story bundle version {version!r} (expected {BUNDLE_VERSION})"
        )
    title = CONTENT_SHAPE.ensure_str(envelope.get("title"), "story bundle 'title'")
    start = CONTENT_SHAPE.ensure_str(envelope.get("start"), "story bundle 'start'")

    scenes_raw = CONTENT_SHAPE.ensure_dict(
        envelope.get("scenes"), "story bundle 'scenes'"
    )
    scenes = {sid: Scene.from_dict(sid, raw) for sid, raw in scenes_raw.items()}

    art_raw = CONTENT_SHAPE.ensure_dict(envelope.get("art", {}), "story bundle 'art'")
    art: dict[str, str] = {}
    for name, value in art_raw.items():
        # An art id is a JSON key here (a filename stem in a story directory),
        # so it needs the check ensure_str would otherwise have done.
        CONTENT_SHAPE.check_printable(name, "story bundle art id")
        art[name] = CONTENT_SHAPE.ensure_str(value, f"story bundle art {name!r}")

    addons_raw = CONTENT_SHAPE.ensure_list(
        envelope.get("addons", []), "story bundle 'addons'"
    )
    addons = tuple(AddonSpec.from_dict(entry) for entry in addons_raw)

    return Story(title=title, start=start, scenes=scenes, art=art, addons=addons)


# --------------------------------------------------------------------------- #
# File I/O and the load_any source.
# --------------------------------------------------------------------------- #


def write_bundle(story: Story, path: Path) -> None:
    """Write ``story`` to ``path`` as a single-file bundle."""
    text = json.dumps(bundle_story(story), indent=2) + "\n"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as err:
        raise ContentError(f"could not write story bundle {path}: {err}") from err


def read_bundle(path: Path) -> Story:
    """Read and parse a single-file bundle at ``path`` into a :class:`Story`."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        raise ContentError(f"story bundle not found: {path}") from err
    # UnicodeDecodeError is a ValueError, not an OSError, so it needs its own arm.
    except (OSError, UnicodeDecodeError) as err:
        raise ContentError(f"could not read story bundle {path}: {err}") from err
    try:
        # A bundle keys its scenes by id like a scene file does, so a repeated
        # key is refused here too rather than silently keeping the last one.
        data = json.loads(
            text, object_pairs_hook=CONTENT_SHAPE.duplicate_key_hook(path.name)
        )
    # JSONDecodeError is a ValueError; deeply nested JSON raises RecursionError.
    except (ValueError, RecursionError) as err:
        raise ContentError(f"{path.name}: invalid JSON ({err})") from err
    return parse_bundle(data)


def is_bundle_path(path: Path) -> bool:
    """Whether ``path`` names a story bundle (by its ``.nanostory`` suffix)."""
    return path.suffix == BUNDLE_SUFFIX


#: The opt-in source that teaches :func:`load_any` to read single-file bundles.
BUNDLE_SOURCE = StorySource("bundle", is_bundle_path, read_bundle)
