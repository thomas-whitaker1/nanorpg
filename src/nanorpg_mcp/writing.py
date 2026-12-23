"""Writing a story directory: create it, then change it one validated piece at a time.

Every write here follows the same contract, which is what makes it safe to hand
to a model that may get things wrong:

1. **Parse before writing.** New content goes through the engine's own parsers
   first; anything they reject comes back as problems and nothing touches disk.
2. **Write atomically.** A file is written to a temporary sibling and moved
   into place, so a failure never leaves half a file behind. A batch
   (``write_scenes``) parses every scene before any file is written, and puts
   back the files it wrote if a later one fails.
3. **Check after writing, and answer about what was written.** The whole
   story is re-read and quick-checked, but the answer lists only the problems
   of the scene just written; the rest of the story is a count under
   ``story`` and a pointer to ``check_story``. Scenes linked but not written
   yet are listed under ``story.unwritten_scenes`` and next steps, never as
   errors -- an unfinished story is normal mid-draft. (A
   whole-story error list on every write drowns the one problem the write
   actually caused.)

An expansion pack is written like any story, with ``base`` naming the story it
layers onto: the checks then run on the merged result, so a link into a base
scene, or a patch of one, is judged the way play will see it.

Only story *directories* are written; a ``.nanostory`` bundle is a finished,
shareable artifact and is read-only here. Rewriting a scene file re-indents it:
the write tools own the formatting of the files they touch.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.analysis.echoes import repeated_prose
from nanorpg.engine.extensions import build_addons
from nanorpg.engine.models import (
    CONTENT_SHAPE,
    AddonSpec,
    ContentError,
    InitialState,
    Problem,
    Scene,
    Story,
    parse_check,
    parse_groups,
    parse_order,
    parse_refrains,
    parse_terms,
)
from nanorpg.engine.scaffold import write_scaffold
from nanorpg_mcp import stories
from nanorpg_mcp.reading import scene_files
from nanorpg_mcp.results import (
    ArgumentError,
    Result,
    StoryPathError,
    brief,
    content_problems,
    located_in,
    problem,
)

__all__ = [
    "ART_COLUMNS",
    "MAX_BATCH",
    "SceneWrite",
    "create_story",
    "remove_scene",
    "replace_file",
    "save_art",
    "save_scene",
    "save_scenes",
    "update_meta",
    "write_files",
    "write_json",
    "write_text",
]

#: What a scene-file or art name may be: a plain file stem, no separators, so a
#: write can never land outside the story's own folders.
_FILE_STEM: Final = re.compile(r"^[A-Za-z0-9_-]+$")

#: Art wider than this may wrap on a narrow terminal (the story format's guidance).
ART_COLUMNS: Final = 70


def write_json(path: Path, data: Any) -> None:
    """Write ``data`` to ``path`` as indented JSON, atomically.

    The text lands in a temporary file beside ``path`` first and is then moved
    over it, so a reader -- or a crash -- never sees a half-written file.
    """
    write_text(path, json.dumps(data, indent=2) + "\n")


def write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (see :func:`write_json`)."""
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        replace_file(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


#: How many times a move into place is tried before its error is raised, and
#: the pause before the first retry (each later one waits a step longer).
REPLACE_TRIES: Final = 8
REPLACE_PAUSE: Final = 0.05


def replace_file(source: str | Path, target: Path) -> None:
    """Move ``source`` over ``target``, retrying a briefly refused move.

    On Windows a rename onto a file another process holds open -- a reader, a
    virus scanner, a second author's write -- fails with ``PermissionError``
    (WinError 5) for a moment. Such a move is retried a few times with a
    short, growing pause (about 1.4 s in all) before the error is raised.
    ``os.replace`` and ``time.sleep`` are looked up at call time, so a test
    can inject a failing move.
    """
    for attempt in range(1, REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(REPLACE_PAUSE * attempt)
    os.replace(source, target)  # the last try: its error is the caller's


#: The starter story's scene ids, in story order (the first is its start).
STARTER_SCENES: Final = ("porch", "cellar", "home")


def create_story(
    path: Path,
    title: str | None,
    template: str,
    start: str | None,
    base: Path | None,
) -> Result:
    """Create a story at ``path`` from ``template``: starter, blank or expansion.

    Every template is written through the scaffold, which refuses an occupied
    path and unwinds a failed write; ``blank`` and ``expansion`` then replace
    its meta and empty its scene file.
    """
    if title is not None:
        CONTENT_SHAPE.ensure_str(title, "title")
    if start is not None:
        CONTENT_SHAPE.ensure_str(start, "start")
    base_story = None
    if template == "expansion":
        if base is None:
            raise ArgumentError(
                "an expansion needs base: the story it layers onto",
                ["Pass base as the path of the story this pack expands."],
            )
        base_story = stories.load(base)
    try:
        write_scaffold(path)
    except ContentError as err:
        # Refusing an occupied path is about the argument, not story content.
        raise StoryPathError(str(err)) from err
    meta_path = path / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if template != "starter":
        write_json(path / "scenes" / "story.json", {})
    if base_story is not None:
        # A pack's start is never used (the base owns it); the base's own start
        # keeps the pack's meta valid on its own.
        meta = {"title": title or f"{base_story.title}: expansion"}
        meta["start"] = base_story.start
    elif template == "blank":
        meta = {"title": title or "Untitled", "start": start or "start"}
    elif title is not None:
        meta["title"] = title
    write_json(meta_path, meta)
    return {
        "ok": True,
        "path": str(path),
        "template": template,
        "title": meta["title"],
        "start": meta["start"],
        "scenes": list(STARTER_SCENES) if template == "starter" else [],
        "next_steps": _created_next_steps(template, meta["start"], base),
    }


def _created_next_steps(template: str, start: str, base: Path | None) -> list[str]:
    """How to go on from each template."""
    if template == "starter":
        first, *others = STARTER_SCENES
        return [
            f"The starter scenes are {', '.join(STARTER_SCENES)}; '{first}' is "
            "the start. Read them with read_scene to see the format in use.",
            "To replace them: write your first scene with write_scene, point "
            "the start at it with set_story_info(start=...), then delete_scene "
            f"'{first}', {', '.join(repr(o) for o in others)} -- the start "
            "scene cannot be deleted until the start has moved.",
            "Run check_story after each few writes.",
        ]
    if template == "blank":
        return [
            f"Write the start scene '{start}' with write_scene, then the scenes "
            "its choices lead to."
        ]
    return [
        "Write new scenes here with write_scene, passing base so each write is "
        "checked against the merged story.",
        "To add choices to a base scene, write that scene id here with text '' "
        "(the base text stays) and only your new choices: they are appended "
        "after the base's, so the base's choice indices never change.",
        f"Check and play it from the base: check_story / play_path with path="
        f"'{base}' and overlays=[this pack].",
    ]


# --------------------------------------------------------------------------- #
# Shared plumbing for the write tools
# --------------------------------------------------------------------------- #


def _story_dir(root: Path) -> Path:
    """``root`` if it is a story directory the write tools may change."""
    if root.is_file():
        raise StoryPathError(
            f"{root} is a file (a .nanostory bundle?); the write tools change "
            "story directories only"
        )
    if not (root / "meta.json").is_file():
        raise StoryPathError(f"{root} is not a story directory (no meta.json there)")
    return root


def _stem(name: str, what: str) -> str:
    """``name`` checked as a safe file stem (a ``.json``/``.txt`` suffix is
    dropped), so no write can escape the story's folders."""
    stem = name.removesuffix(".json").removesuffix(".txt")
    if not _FILE_STEM.match(stem):
        raise ArgumentError(
            f"{what} {name!r} must be letters, digits, '_' or '-' only",
            [f"Pick a simple {what} such as 'act2' or 'forest_path'."],
        )
    return stem


def _read_object(path: Path) -> dict[str, Any]:
    """The JSON object in ``path`` (``{}`` if it does not exist yet).

    Refuses -- rather than overwrites -- a file that does not hold a JSON
    object, so a write can never clobber something it could not read.
    """
    if not path.exists():
        return {}
    try:
        data = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=CONTENT_SHAPE.duplicate_key_hook(path.name),
        )
    except (ValueError, RecursionError) as err:
        raise ContentError(f"{path.name}: invalid JSON ({err})") from err
    return CONTENT_SHAPE.ensure_dict(data, path.name)


def _composed(root: Path, base: Path | None) -> Story:
    """The story a write is judged in: ``root`` itself, or merged onto ``base``."""
    return stories.compose(base, [root]) if base is not None else stories.compose(root)


def _repeats(root: Path, base: Path | None) -> list[str]:
    """The repeated-prose warnings of a story, or none while it does not parse."""
    try:
        return [f.message for f in repeated_prose(_composed(root, base))]
    except ContentError:
        return []


def _after_write(root: Path, base: Path | None) -> tuple[list[Result], list[str]]:
    """The story's problems after a write, and the unwritten scenes it links to.

    With ``base``, ``root`` is an expansion pack and the merged story is what is
    judged. A broken *other* file is reported, not raised: the write landed.
    """
    try:
        story = _composed(root, base)
    except ContentError as err:
        return content_problems(err.problems), []
    wanted = {c.goto for scene in story.scenes.values() for c in scene.choices}
    wanted |= {
        exit_id
        for scene in story.scenes.values()
        if scene.region is not None
        for exit_id in scene.region.exits
    }
    return stories.quick_problems(story), sorted(wanted - set(story.scenes))


_PENDING: Final = frozenset({"dangling-goto", "region-missing-exit"})

#: Problems a write answer leaves to check_story: pending links are listed as
#: unwritten scenes instead, and these lint codes are noise while drafting (art
#: is written before the scene that shows it; an orphan is usually a scene
#: whose link is written next).
_DRAFT_NOISE: Final = frozenset(
    {"dangling-goto", "region-missing-exit", "unreachable-scene", "unreferenced-art"}
)


def _answer(
    root: Path,
    base: Path | None,
    concerns: Callable[[Result], bool],
    deferred: frozenset[str] = frozenset(),
    **fields: Any,
) -> Result:
    """A write's answer: what was done, the problems it concerns, a status.

    ``concerns`` picks the problems that belong to this write (those of the
    scene written, say); everything else is a count under ``story``.
    Problems with a code in ``deferred`` are left to check_story, and said so.
    """
    problems, missing = _after_write(root, base)
    held = [p for p in problems if p["code"] in deferred]
    problems = [p for p in problems if p["code"] not in deferred]
    mine = [p for p in problems if p["code"] not in _DRAFT_NOISE and concerns(p)]
    others = [p for p in problems if p["code"] not in _DRAFT_NOISE and p not in mine]
    errors = sum(p["severity"] == "error" for p in others)
    steps = [
        f"Write scene '{scene_id}' next: a choice links to it." for scene_id in missing
    ]
    if mine:
        steps.insert(0, "Fix the problems listed here (each has a fix).")
    unshown = len(mine) - _MINE_SHOWN
    if unshown > 0:
        steps.insert(
            1,
            f"{unshown} more problem(s) of the scenes written are not listed: "
            "check_story with prefix or files set to them lists them all.",
        )
    if errors:
        steps.append(
            f"{errors} error(s) elsewhere stop the story loading or playing; "
            "check_story lists them."
        )
    if held:
        steps.append(
            f"{len(held)} group-broken problem(s) left to check_story: a group "
            "is often declared before the scenes that keep it are written. "
            "Run check_story once they are."
        )
    if not steps:
        steps.append(
            "Nothing is waiting to be written. When the story is complete, run "
            "check_story with depth='full', then play_path to read it."
        )
    return {
        "ok": True,
        "path": str(root),
        **fields,
        "saved": True,
        "problems": mine[:_MINE_SHOWN],
        **({"problems_not_shown": unshown} if unshown > 0 else {}),
        **({"deferred_to_check_story": len(held)} if held else {}),
        "story": {
            "errors_elsewhere": errors,
            "warnings_elsewhere": len(others) - errors,
            "elsewhere": [brief(p) for p in others][:_ELSEWHERE_SHOWN],
            "unwritten_scenes": missing,
        },
        "next_steps": steps,
    }


#: How many problems elsewhere a write answer names (check_story has them all).
_ELSEWHERE_SHOWN: Final = 10

#: How many of its own problems a write answer lists (a batch can have many).
_MINE_SHOWN: Final = 25


def _about(scene_id: str) -> Callable[[Result], bool]:
    """Selects the problems located in scene ``scene_id``."""
    return lambda p: located_in(p, {scene_id})


# --------------------------------------------------------------------------- #
# The write tools
# --------------------------------------------------------------------------- #


def _target_file(
    root: Path, scene_id: str, file: str | None, located: Mapping[str, str]
) -> str:
    """Which scene file ``scene_id`` is written to, relative to ``root``.

    ``located`` maps each scene id to its file (the story's, plus any placed
    earlier in the same batch). An existing scene stays where it is. A new one
    goes to ``file`` if given, else to the file of the scene its id extends
    (``x_y`` joins ``x``), else to the story's only scene file, else beside the
    start scene, else to ``scenes/story.json``.
    """
    current = located.get(scene_id)
    if file is not None:
        wanted = f"scenes/{_stem(file, 'file name')}.json"
        if current is not None and current != wanted:
            raise ArgumentError(
                f"scene '{scene_id}' already lives in {current}",
                [
                    "Omit file to update the scene where it is, or delete_scene "
                    "it first to move it."
                ],
            )
        return wanted
    if current is not None:
        return current
    # A new scene named after an existing one (e2_yard_win after e2_yard)
    # joins that scene's file: a part's scenes stay together.
    owners = [sid for sid in located if scene_id.startswith(sid + "_")]
    if owners:
        return located[max(owners, key=len)]
    existing = sorted(set(located.values()))
    if len(existing) == 1:
        return existing[0]
    start = _read_object(root / "meta.json").get("start")
    start_file = located.get(start) if isinstance(start, str) else None
    return start_file if start_file is not None else "scenes/story.json"


#: The most scenes one write_scenes call takes: a region and its inner scenes
#: fit easily, and the answer stays small.
MAX_BATCH: Final = 200


@dataclass(frozen=True)
class SceneWrite:
    """One scene to write: its fields as given, and how to write them.

    ``raw`` is the scene as the tool got it (text, choices, paragraphs, art,
    region). ``labels`` keeps the scene's current choices and relabels them;
    ``remove_region`` drops a region the scene declares (else it is kept).
    """

    scene_id: str
    raw: dict[str, Any]
    file: str | None = None
    labels: tuple[str, ...] | None = None
    remove_region: bool = False


def save_scene(
    root: Path,
    scene_id: str,
    raw: dict[str, Any],
    file: str | None,
    base: Path | None = None,
    remove_region: bool = False,
    labels: Sequence[str] | None = None,
) -> Result:
    """Parse ``raw`` as scene ``scene_id`` and write it into its scene file.

    A region the scene already declares is kept when ``raw`` has none, unless
    ``remove_region`` (which drops it on purpose, not by omission).
    With ``labels``, the scene's current choices are kept and relabelled.
    """
    write = SceneWrite(
        scene_id,
        raw,
        file,
        tuple(labels) if labels is not None else None,
        remove_region,
    )
    root = _story_dir(root)
    [record] = _write_scenes(root, [write], base)
    return _dropped_step(_answer(root, base, _about(scene_id), **record), [record])


def save_scenes(
    root: Path, writes: Sequence[SceneWrite], base: Path | None = None
) -> Result:
    """Write several scenes as one change: all parse, then all land.

    Every scene is parsed first, and every problem of every scene is reported
    at once; if any fails, nothing is written. The files are then written
    together -- if one cannot be, those already written are put back -- and
    the answer lists only the problems of the scenes written.
    """
    root = _story_dir(root)
    if not writes:
        raise ArgumentError(
            "no scene to write", ["Pass scenes as a list of at least one scene."]
        )
    records = _write_scenes(root, writes, base)
    ids = {record["scene_id"] for record in records}
    answer = _answer(
        root,
        base,
        lambda p: located_in(p, ids),
        scenes=records,
        files=sorted({record["file"] for record in records}),
    )
    return _dropped_step(answer, records)


def _dropped_step(answer: Result, records: Sequence[Result]) -> Result:
    """Lead the next steps with any field a rewrite removed, and how to undo it."""
    dropped = [
        f"'{record['scene_id']}' ({', '.join(record['dropped'])})"
        for record in records
        if "dropped" in record
    ]
    if dropped:
        answer["next_steps"].insert(
            0,
            "This write removed fields the scene had, because it left them out: "
            f"{'; '.join(dropped)}. If that was not meant, write the scene again "
            "with them -- their old values are under dropped.",
        )
    return answer


def _write_scenes(
    root: Path, writes: Sequence[SceneWrite], base: Path | None
) -> list[Result]:
    """Parse every write, then write their files; one record per scene."""
    counted = Counter(write.scene_id for write in writes)
    repeated = sorted(scene_id for scene_id, n in counted.items() if n > 1)
    if repeated:
        raise ArgumentError(
            f"scene(s) {', '.join(repr(s) for s in repeated)} appear more than "
            "once in this write",
            ["Pass each scene once, with all of its fields."],
        )
    located = scene_files(root)
    data: dict[str, dict[str, Any]] = {}
    patched = _base_story(base)
    failed: list[Problem] = []
    records: list[Result] = []
    for write in writes:
        relative = _target_file(root, write.scene_id, write.file, located)
        if relative not in data:
            data[relative] = _read_object(root / relative)
        scenes = data[relative]
        raw = dict(write.raw)
        existing = scenes.get(write.scene_id)
        kept = _keep_choices(write.scene_id, raw, existing, write.labels)
        kept += _keep_region(write.scene_id, raw, existing, write.remove_region)
        try:
            # Parse before writing: nothing the engine would refuse reaches disk.
            Scene.from_dict(write.scene_id, raw)
        except ContentError as err:
            failed += err.problems
            continue
        record: Result = {
            "scene_id": write.scene_id,
            "file": relative,
            "action": "replaced" if write.scene_id in scenes else "created",
        }
        if kept:
            record["kept"] = kept
        if isinstance(existing, dict):
            # Said, never silent: a rewrite that leaves out a field the scene
            # had removes it, and art or paragraphs are easily left out.
            # Its old value rides along, so the removal can be undone.
            dropped = {k: existing[k] for k in sorted(set(existing) - set(raw))}
            if dropped:
                record["dropped"] = dropped
        base_scene = patched.get(write.scene_id)
        if base_scene is not None:
            record["action"] = "patched the base scene"
            first = len(base_scene.choices)
            record["appended_at"] = [
                first + i for i in range(len(raw.get("choices", [])))
            ]
        scenes[write.scene_id] = raw
        located[write.scene_id] = relative
        records.append(record)
    if failed:
        raise ContentError.collect(failed)
    write_files(
        {
            root / relative: json.dumps(scenes, indent=2) + "\n"
            for relative, scenes in data.items()
        }
    )
    return records


def write_files(texts: Mapping[Path, str]) -> None:
    """Write several files as one change: all land, or none changes.

    Each is written atomically (:func:`write_text`); if one fails, the files
    already written are put back as they were (or removed, if new) before the
    error is raised.
    """
    before = {path: path.read_bytes() if path.exists() else None for path in texts}
    done: list[Path] = []
    try:
        for path, text in texts.items():
            path.parent.mkdir(exist_ok=True)
            write_text(path, text)
            done.append(path)
    except BaseException:
        for path in done:
            old = before[path]
            if old is None:
                path.unlink()
            else:
                write_text(path, old.decode("utf-8"))
        raise


def _keep_choices(
    scene_id: str,
    raw: dict[str, Any],
    existing: Any,
    labels: Sequence[str] | None,
) -> list[str]:
    """With ``labels``, carry the current scene's choices into ``raw``, relabelled.

    Each choice keeps its goto, conditions, effect, once and locked; only its
    label changes, by index. Filling a stub is mostly this.
    """
    if labels is None:
        return []
    if "choices" in raw:
        raise ArgumentError(
            f"scene '{scene_id}': pass choices or labels, not both",
            [
                "labels keeps the scene's current choices and changes only their "
                "labels; choices replaces them all. Pass one."
            ],
        )
    choices = existing.get("choices") if isinstance(existing, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ArgumentError(
            f"scene '{scene_id}' has no choices written here to relabel",
            [
                "labels relabels the choices of a scene already in this story "
                "(read_scene lists them); for a new scene, pass choices."
            ],
        )
    if len(labels) != len(choices):
        raise ArgumentError(
            f"scene '{scene_id}' has {len(choices)} choice(s) but labels has "
            f"{len(labels)}: give one label per choice, in order",
            [f"Call read_scene on '{scene_id}' to see its choices, by index."],
        )
    raw["choices"] = [
        {
            **CONTENT_SHAPE.ensure_dict(choice, f"scene '{scene_id}' choice {i}"),
            "label": label,
        }
        for i, (choice, label) in enumerate(zip(choices, labels, strict=True))
    ]
    return ["choices"]


def _keep_region(
    scene_id: str, raw: dict[str, Any], existing: Any, remove: bool
) -> list[str]:
    """Carry the region of the scene being replaced into ``raw``.

    A rewrite that omits ``region`` keeps the one the scene declares, so a
    skeleton stub filled in prose never loses its contract silently; only
    ``remove`` drops it. Returns what was kept (``["region"]`` or nothing).
    """
    if remove and "region" in raw:
        raise ArgumentError(
            f"scene '{scene_id}': pass region or remove_region, not both",
            [
                "Pass region to replace the scene's region, or remove_region="
                "true (and no region) to drop it."
            ],
        )
    if remove or "region" in raw or not isinstance(existing, dict):
        return []
    if "region" not in existing:
        return []
    raw["region"] = existing["region"]
    return ["region"]


def _base_story(base: Path | None) -> Mapping[str, Scene]:
    """The base story's scenes, when writing a pack that may patch them."""
    if base is None:
        return {}
    try:
        return stories.compose(base).scenes
    except ContentError:
        return {}


def remove_scene(
    root: Path, scene_ids: str | Sequence[str], base: Path | None = None
) -> Result:
    """Delete one scene, or several, from their files; report what now dangles.

    Every id is checked before anything is deleted, so a list with one bad id
    deletes nothing.
    """
    root = _story_dir(root)
    ids = [scene_ids] if isinstance(scene_ids, str) else list(dict.fromkeys(scene_ids))
    if not ids:
        raise ArgumentError(
            "no scene to delete", ["Pass the id of the scene to delete."]
        )
    start = _read_object(root / "meta.json").get("start")
    located = scene_files(root)
    for scene_id in ids:
        if start == scene_id:
            raise ArgumentError(
                f"scene '{scene_id}' is the story's start scene",
                [
                    "Point the start at another scene with set_story_info first, "
                    "or rewrite this scene with write_scene instead."
                ],
            )
        if scene_id not in located:
            raise ArgumentError(
                f"no scene '{scene_id}' in any scene file",
                ["Call story_overview to list every scene id and its file."],
            )
    by_file: dict[str, list[str]] = {}
    for scene_id in ids:
        by_file.setdefault(located[scene_id], []).append(scene_id)
    for relative, gone in by_file.items():
        target = root / relative
        data = _read_object(target)
        for scene_id in gone:
            del data[scene_id]
        write_json(target, data)
    fields: dict[str, Any] = (
        {"scene_id": ids[0], "file": located[ids[0]]}
        if isinstance(scene_ids, str)
        else {"scene_ids": ids, "files": sorted(by_file)}
    )
    return _answer(
        root,
        base,
        lambda p: located_in(p, ids),
        **fields,
        action="deleted",
    )


def save_art(root: Path, art_id: str, text: str, base: Path | None = None) -> Result:
    """Write ``text`` as ``art/<art_id>.txt``."""
    root = _story_dir(root)
    stem = _stem(art_id, "art id")
    body = text.rstrip("\n")
    CONTENT_SHAPE.check_printable(body, f"art {stem!r}")
    target = root / "art" / f"{stem}.txt"
    action = "replaced" if target.exists() else "created"
    target.parent.mkdir(exist_ok=True)
    write_text(target, body + "\n")
    answer = _answer(
        root,
        base,
        lambda p: p["code"] == "missing-art" and f"art '{stem}'" in p["message"],
        art_id=stem,
        file=f"art/{stem}.txt",
        action=action,
    )
    wide = [
        str(number)
        for number, line in enumerate(body.splitlines(), 1)
        if len(line) > ART_COLUMNS
    ]
    if wide:
        answer["problems"].append(
            problem(
                "warning",
                "wide-art",
                f"art '{stem}' line(s) {', '.join(wide)} are wider than "
                f"{ART_COLUMNS} columns",
            )
        )
    return answer


def update_meta(
    root: Path,
    title: str | None,
    start: str | None,
    addons: Sequence[str | dict[str, Any]] | None,
    base: Path | None = None,
    initial: dict[str, Any] | None = None,
    terms: dict[str, Any] | None = None,
    groups: dict[str, Any] | None = None,
    check: str | None = None,
    refrains: Sequence[str] | None = None,
    order: int | None = None,
) -> Result:
    """Change meta.json's title, start scene, addons, starting state, terms,
    groups, check mode, refrains or launcher order."""
    root = _story_dir(root)
    changes = {
        "title": title,
        "start": start,
        "addons": addons,
        "initial": initial,
        "terms": terms,
        "groups": groups,
        "check": check,
        "refrains": refrains,
        "order": order,
    }
    changed = [name for name, value in changes.items() if value is not None]
    if not changed:
        raise ArgumentError(
            "nothing to change",
            [
                "Pass at least one of title, start, addons, initial, terms, "
                "groups, check, refrains or order."
            ],
        )
    meta_path = root / "meta.json"
    meta = _read_object(meta_path)
    if title is not None:
        meta["title"] = CONTENT_SHAPE.ensure_str(title, "meta.json 'title'")
    if start is not None:
        meta["start"] = CONTENT_SHAPE.ensure_str(start, "meta.json 'start'")
    if addons:
        # Resolved now, so an unknown name or a bad option never reaches disk.
        build_addons([AddonSpec.from_dict(entry) for entry in addons])
        meta["addons"] = list(addons)
    elif addons is not None:
        meta.pop("addons", None)
    if initial is not None:
        # Parsed now, so a bad value never reaches disk; stored as written.
        parsed = InitialState.from_dict(initial)
        if parsed.to_dict():
            meta["initial"] = parsed.to_dict()
        else:
            meta.pop("initial", None)
    if terms:
        # Parsed now, so a bad term never reaches disk; stored as written.
        parse_terms(terms)
        meta["terms"] = terms
    elif terms is not None:
        meta.pop("terms", None)
    if groups:
        # Parsed now, so a bad group never reaches disk; stored as written.
        parse_groups(groups)
        meta["groups"] = groups
    elif groups is not None:
        meta.pop("groups", None)
    if check is not None:
        # "whole" is the default, so it is written by leaving the field out.
        if parse_check(check) == "whole":
            meta.pop("check", None)
        else:
            meta["check"] = check
    if refrains:
        # Parsed now, so a bad refrain never reaches disk.
        meta["refrains"] = list(parse_refrains(list(refrains)))
    elif refrains is not None:
        meta.pop("refrains", None)
    if order:
        # Parsed now, so a bad order never reaches disk.
        meta["order"] = parse_order(order)
    elif order is not None:
        meta.pop("order", None)
    repeats = _repeats(root, base) if refrains is not None else []
    write_json(meta_path, meta)
    silenced: Result = {}
    if repeats:
        # One refrain can cover more passages than the one it was meant for.
        left = _repeats(root, base)
        silenced = {"silenced": [m for m in repeats if m not in left]}
    return _answer(
        root,
        base,
        lambda p: (
            p["code"]
            in {"missing-start", "unknown-term", "unused-term", "repeated-prose"}
            or "addon" in p["message"]
            or "initial" in p["message"]
            or "term" in p["message"]
            or "group" in p["message"]
        ),
        # Meta often lands before the scenes that keep a group.
        frozenset({"group-broken"}),
        changed=changed,
        now_set=sorted(meta),
        **silenced,
    )
