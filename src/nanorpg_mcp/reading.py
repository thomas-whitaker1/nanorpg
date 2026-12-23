"""Reading a story the way an author needs to: the map first, then one scene.

``export_story`` returns everything at once, which is the wrong shape for a
model working on one scene of a ninety-scene story: it buries the scene in the
payload and spends the context it needs for writing. These readers return
just enough:

- :func:`overview` -- every scene as one line of where it leads, every flag,
  item and var with where it is set and read, and the quick check's problems.
- :func:`scene_detail` -- one scene exactly as authored (the shape
  ``write_scene`` takes back), which file holds it, and what links to it.

Both read a story *mid-draft*: a scene linking to one not yet written is shown,
not refused, because that is what an unfinished story looks like. And both read
a story that does not even *parse*: the scenes are then listed, and shown, as
written in their files, beside the problems that stop them loading -- a broken
scene is exactly the one an agent most needs to see before rewriting it.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.bundle import bundle_story
from nanorpg.engine.models import Choice, Condition, ContentError, Story
from nanorpg_mcp import stories
from nanorpg_mcp.paging import (
    PAGE_KEYS,
    PAGE_PROBLEMS,
    PAGE_SCENES,
    counts,
    page_of,
    past_the_end,
)
from nanorpg_mcp.results import ArgumentError, Result, content_problems
from nanorpg_mcp.scope import Scope, scope_for

__all__ = [
    "PREVIEW_CHARS",
    "choice_line",
    "overview",
    "preview",
    "raw_scenes",
    "scene_detail",
    "scene_files",
    "unknown_region",
    "unknown_scene",
]

#: How the state table names the story's declared starting state as a setter.
START_MARK: Final = "(start)"

#: How many links into a scene read_scene lists (a hub can have hundreds).
LINKS_SHOWN: Final = 15

#: How much of a scene's text the overview shows: enough to recognise it.
PREVIEW_CHARS: Final = 70


def raw_scenes(root: Path) -> dict[str, tuple[str, Any]]:
    """Every scene in the story directory ``root``, exactly as its file has it.

    Maps scene id -> (file relative to ``root``, the raw JSON value). Nothing
    here is validated -- that is the point: it is how a scene the engine
    refuses can still be shown. A bundle, or a file that is not a JSON object,
    contributes nothing; the first file (by name) to define an id wins.
    """
    found: dict[str, tuple[str, Any]] = {}
    scenes_dir = root / "scenes"
    if not scenes_dir.is_dir():
        return found
    for file in sorted(scenes_dir.glob("*.json")):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            for scene_id, raw in data.items():
                found.setdefault(scene_id, (f"scenes/{file.name}", raw))
    return found


def scene_files(root: Path) -> dict[str, str]:
    """Map each scene id in the story directory ``root`` to its scene file."""
    return {scene_id: file for scene_id, (file, _raw) in raw_scenes(root).items()}


def preview(text: str) -> str:
    """The opening of ``text`` on one line, cut at a word where possible."""
    flat = " ".join(text.split())
    if len(flat) <= PREVIEW_CHARS:
        return flat
    cut = flat[:PREVIEW_CHARS].rsplit(" ", 1)[0]
    return cut + "..."


def choice_line(index: int, choice: Choice) -> str:
    """One choice as a compact line: index, label, target, and its markers."""
    marks = [
        mark
        for mark, present in (
            ("when", choice.when is not None),
            ("if", choice.condition is not None),
            ("once", choice.once),
            ("effect", choice.effect is not None),
        )
        if present
    ]
    suffix = f" [{', '.join(marks)}]" if marks else ""
    return f"{index}: {choice.label!r} -> {choice.goto}{suffix}"


def _where(scene_id: str, index: int) -> str:
    """A choice's address as overview and read_scene print it."""
    return f"{scene_id}#{index}"


def _where_paragraph(scene_id: str, index: int) -> str:
    """A paragraph's address, told apart from a choice's at a glance."""
    return f"{scene_id} paragraph {index}"


#: One place a key is written or read: its address, and the scene it is in
#: (``None`` for the starting state, a term, or a region's assume).
_Place = tuple[str, str | None]

#: What an address outside every scene is grouped under in a narrowed table.
_START_GROUP: Final = "start"
_TERM_GROUP: Final = "terms"


def _state_usage(
    story: Story,
    scope: Scope | None = None,
    files: Mapping[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Every flag, item and var: which choices write it and which read it.

    With a narrowed ``scope``, the *local key listing* of that slice: only the
    keys some scene in it sets or reads, each with its setters and readers in
    the slice by address, those elsewhere counted by scene-id prefix, and
    ``local`` true when nothing outside the slice sets or reads it (a key the
    slice must clear on its way out, if it is ever reused). A slice picked by
    file counts what is elsewhere by file (``files`` locates each scene), so a
    same-prefix scene in another file is told apart.
    """
    usage: dict[str, dict[str, dict[str, list[_Place]]]] = {
        "flags": {},
        "items": {},
        "vars": {},
    }

    def note(kind: str, name: str, role: str, where: str, scene: str | None) -> None:
        entry = usage[kind].setdefault(name, {"set_by": [], "read_by": []})
        entry[role].append((where, scene))

    # Declared starting state is listed as set by "(start)".
    for name in story.initial.flags:
        note("flags", name, "set_by", START_MARK, None)
    for item in story.initial.items:
        note("items", item, "set_by", START_MARK, None)
    for name, _value in story.initial.vars:
        note("vars", name, "set_by", START_MARK, None)

    for scene_id, scene in story.scenes.items():
        for index, choice in enumerate(scene.choices):
            where = _where(scene_id, index)
            if choice.effect is not None:
                for name, _value in choice.effect.set_flags:
                    note("flags", name, "set_by", where, scene_id)
                for item in (*choice.effect.add_items, *choice.effect.remove_items):
                    note("items", item, "set_by", where, scene_id)
                for op in choice.effect.var_ops:
                    note("vars", op.name, "set_by", where, scene_id)
            for gate in choice.gates:
                _note_reads(note, gate, where, scene_id)
        for index, paragraph in enumerate(scene.paragraphs):
            _note_reads(
                note, paragraph.condition, _where_paragraph(scene_id, index), scene_id
            )
        if scene.region is not None and scene.region.assume is not None:
            where = f"{scene_id} region assume"
            _note_reads(note, scene.region.assume, where, scene_id)
    for term in story.terms:
        for index, case in enumerate(term.cases):
            _note_reads(note, case.condition, f"term {term.name} case {index}", None)

    if scope is None or not scope.narrowed:
        return {
            kind: [
                {"name": name, **_addresses(entry)}
                for name, entry in sorted(names.items())
            ]
            for kind, names in usage.items()
        }
    return {
        kind: [
            _local_entry(name, entry, scope.scenes, files if scope.files else None)
            for name, entry in sorted(names.items())
            if any(
                scene in scope.scenes
                for places in entry.values()
                for _where_, scene in places
            )
        ]
        for kind, names in usage.items()
    }


def _addresses(entry: dict[str, list[_Place]]) -> dict[str, list[str]]:
    """``entry``'s places as addresses, each list deduplicated in story order."""
    return {
        role: list(dict.fromkeys(where for where, _scene in places))
        for role, places in entry.items()
    }


def _group(
    where: str, scene: str | None, files: Mapping[str, str] | None = None
) -> str:
    """The group an address outside a slice is counted under: its prefix, or
    its file's name when ``files`` is given."""
    if scene is None:
        return _START_GROUP if where == START_MARK else _TERM_GROUP
    if files is not None:
        return Path(files.get(scene, scene)).stem
    head, sep, _rest = scene.partition("_")
    return head + sep


def _local_entry(
    name: str,
    entry: dict[str, list[_Place]],
    inside: frozenset[str],
    files: Mapping[str, str] | None,
) -> dict[str, Any]:
    """One key of a slice's local key listing (see :func:`_state_usage`)."""
    listed: dict[str, Any] = {"name": name}
    local = True
    for role, places in entry.items():
        here = [where for where, scene in places if scene in inside]
        listed[role] = list(dict.fromkeys(here))
        away: dict[str, int] = {}
        for where, scene in dict.fromkeys(places):
            if scene not in inside:
                group = _group(where, scene, files)
                away[group] = away.get(group, 0) + 1
        if away:
            local = False
            listed[role.replace("_by", "_elsewhere")] = dict(sorted(away.items()))
    listed["local"] = local
    return listed


def _note_reads(
    note: Callable[[str, str, str, str, str | None], None],
    condition: Condition,
    where: str,
    scene: str | None,
) -> None:
    """Record every name ``condition`` reads as read by ``where``."""
    for name in condition.read_flags():
        note("flags", name, "read_by", where, scene)
    for item in condition.read_items():
        note("items", item, "read_by", where, scene)
    for var in condition.read_vars():
        note("vars", var, "read_by", where, scene)


def _unparsed_overview(root: Path, err: ContentError) -> Result:
    """The map of a story that does not load: its scenes as written, and why."""
    problems = content_problems(err.problems)
    broken = {p["scene"] for p in problems if "scene" in p}
    scenes = [
        {"id": scene_id, "file": file, "parses": scene_id not in broken}
        for scene_id, (file, _raw) in raw_scenes(root).items()
    ]
    return {
        "ok": True,
        "path": str(root),
        "parses": False,
        "scenes": scenes,
        "problems": problems,
        "next_steps": [
            "The story does not load yet. Read each scene marked parses: false "
            "with read_scene (it shows the scene as written), fix the fields "
            "its problems name, and write it back with write_scene.",
            "Then call story_overview again for the full map.",
        ],
    }


def overview(
    root: Path,
    overlays: Sequence[Path],
    prefix: str | None = None,
    wanted_files: Sequence[str] | None = None,
    show: str | None = None,
    page: int | None = None,
    key: str | None = None,
) -> Result:
    """The whole story as a map: scenes, state vocabulary, and problems.

    ``prefix`` and ``wanted_files`` narrow it to one author's slice: its
    scenes, its local key listing (:func:`_state_usage`), and the problems
    located in it. ``show`` is ``all``, or just the ``scenes`` or ``keys``;
    left out, it is ``scenes`` for a part (the key listing dwarfs the scenes
    there) and ``all`` for the whole story.
    A story of more than :data:`PAGE_SCENES` scenes, asked for whole, answers
    with a summary instead of the lists; ``page`` pages through them. ``key``
    answers about that one flag, item or var: every setter and reader.
    """
    try:
        story = stories.compose(root, overlays)
    except ContentError as err:
        if not root.is_dir():
            raise
        return _unparsed_overview(root, err)
    files = scene_files(root)
    for overlay in overlays:
        for scene_id, file in scene_files(overlay).items():
            files.setdefault(scene_id, str(overlay / file))
    scope = scope_for(story, files, prefix, wanted_files)
    if show is None:
        show = "scenes" if scope.narrowed else "all"
    scenes: list[Result] = []
    for scene_id, scene in story.scenes.items():
        if scene_id not in scope.scenes:
            continue
        entry: Result = {"id": scene_id}
        if scene_id in files:
            entry["file"] = files[scene_id]
        entry["text"] = preview(scene.text)
        if scene.paragraphs:
            entry["paragraphs"] = len(scene.paragraphs)
        if scene.choices:
            entry["choices"] = [
                choice_line(i, choice) for i, choice in enumerate(scene.choices)
            ]
        else:
            entry["ending"] = True
        scenes.append(entry)
    every = stories.quick_problems(story)
    problems = [p for p in every if scope.holds(p)]
    missing = sorted(
        {
            choice.goto
            for sid in scope.scenes
            for choice in story.scenes[sid].choices
            if choice.goto not in story.scenes
        }
    )
    if key is not None:
        return _one_key(root, story, key)
    bundled = bundle_story(story)
    big = len(story.scenes) > PAGE_SCENES
    result: Result = {"ok": True, "path": str(root), "parses": True}
    if show == "all":
        # The story-wide header; a call for just scenes or keys leaves it out.
        result.update(
            title=story.title,
            start=story.start,
            addons=[spec.name for spec in story.addons],
            initial=story.initial.to_dict(),
            # On a large story the term table is one line per term.
            terms=_brief_terms(story) if big else bundled.get("terms", {}),
            groups=bundled.get("groups", {}),
        )
    if scope.narrowed:
        result["scope"] = scope.describe()
    state = _state_usage(story, scope, files)
    steps = _overview_next_steps(missing, problems)
    if not scope.narrowed and big and page is None:
        # Too large to list whole: say what is there and how to see it.
        result["summary"] = _summary(story, files, state)
        steps.insert(
            0,
            f"This story has {len(story.scenes)} scenes, too many to list at "
            "once: pass prefix and/or files (summary lists them) to see one "
            "part, or page=1 to page through every scene.",
        )
    else:
        number = page or 1
        keys = [(kind, entry) for kind, entries in state.items() for entry in entries]
        shown_scenes, scene_note = page_of(scenes, number, PAGE_SCENES)
        shown_keys, key_note = page_of(keys, number, PAGE_KEYS)
        pages = max(scene_note["pages"], key_note["pages"])
        if number > pages:
            raise past_the_end(number, pages, "this overview")
        if show != "keys":
            result["scenes"] = shown_scenes
        if show != "scenes":
            result["state"] = {
                kind: [entry for k, entry in shown_keys if k == kind] for kind in state
            }
        if pages > 1:
            result["page"] = {
                "page": number,
                "pages": pages,
                "scenes": scene_note["showing"],
                "keys": key_note["showing"],
            }
            if number < pages:
                steps.insert(
                    0,
                    f"This is page {number} of {pages}: call story_overview "
                    f"again with page={number + 1} (same filters) for more.",
                )
    if show == "all":
        result["art"] = sorted(story.art)
    if scope.narrowed and scope.scenes and show == "scenes":
        steps.append(
            "show='keys' (same filters) lists the flags, items and vars this "
            "part sets and reads; show='all' gives everything."
        )
    result["problems"] = problems[:PAGE_PROBLEMS]
    if len(problems) > PAGE_PROBLEMS:
        result["problem_counts"] = counts(problems)
        steps.append(
            f"Only the first {PAGE_PROBLEMS} of {len(problems)} problems are "
            "listed (problem_counts counts them all): check_story pages "
            "through them, and takes the same prefix and files."
        )
    if scope.narrowed:
        result["problems_elsewhere"] = len(every) - len(problems)
        if not scope.scenes:
            steps.insert(0, _no_match(story, files))
    result["next_steps"] = steps
    return result


def _one_key(root: Path, story: Story, key: str) -> Result:
    """Every setter and reader of the flag, item or var named ``key``."""
    state = _state_usage(story)
    found = {
        kind: [entry for entry in entries if entry["name"] == key]
        for kind, entries in state.items()
    }
    if not any(found.values()):
        names = sorted({e["name"] for entries in state.values() for e in entries})
        close = difflib.get_close_matches(key, names, n=3)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise ArgumentError(
            f"no flag, item or var named '{key}' is set or read anywhere.{hint}",
            ["Call story_overview with show='keys' to list the keys."],
        )
    return {
        "ok": True,
        "path": str(root),
        "key": key,
        "state": found,
        "next_steps": [
            "Addresses are scene#choice (a choice's effect or condition), "
            "'scene paragraph N', 'scene region assume', '(start)' or 'term'."
        ],
    }


def _brief_terms(story: Story) -> dict[str, str]:
    """Each term as one line: its cases' texts in order, then its else."""
    return {
        term.name: " | ".join(
            [*(case.text for case in term.cases), f"else {term.default}"]
        )
        for term in story.terms
    }


def _summary(
    story: Story, files: dict[str, str], state: dict[str, list[dict[str, Any]]]
) -> Result:
    """A large story at a glance: how many scenes, where, and how much state."""
    by_file: dict[str, int] = {}
    for scene_id in story.scenes:
        file = files.get(scene_id, "(no file)")
        by_file[file] = by_file.get(file, 0) + 1
    by_prefix: dict[str, int] = {}
    for scene_id in story.scenes:
        group = _group(scene_id, scene_id)
        by_prefix[group] = by_prefix.get(group, 0) + 1
    return {
        "scenes": len(story.scenes),
        "endings": sum(1 for scene in story.scenes.values() if not scene.choices),
        "by_prefix": dict(sorted(by_prefix.items())),
        "by_file": dict(sorted(by_file.items())),
        "keys": {kind: len(entries) for kind, entries in state.items()},
    }


def _no_match(story: Story, files: dict[str, str]) -> str:
    """What to try when a filter matched no scene: the prefixes and files."""
    prefixes = sorted(
        {sid.split("_", 1)[0] + "_" for sid in story.scenes if "_" in sid}
    )
    named = sorted(set(files.values()))
    return (
        "No scene matches that prefix and files. Scene id prefixes: "
        f"{', '.join(prefixes[:_HINTS]) or 'none'}; scene files: "
        f"{', '.join(named[:_HINTS])}"
        + (" ..." if len(named) > _HINTS else "")
        + ". New scenes are fine: write_scene(file=...) creates the file."
    )


def _overview_next_steps(missing: list[str], problems: list[Result]) -> list[str]:
    """Point at unwritten scenes first, then at fixing, then at reading."""
    steps = [
        f"Scene '{scene_id}' is linked but not written yet: write it with write_scene."
        for scene_id in missing
    ]
    if any(p["severity"] == "error" for p in problems):
        steps.append("Fix the errors under problems (each has a fix).")
    steps.append("Read any scene in full with read_scene before changing it.")
    return steps


#: How many prefixes or files a no-match hint names.
_HINTS: Final = 40


def unknown_scene(scene_id: str, known: Sequence[str]) -> ArgumentError:
    """The error for an id that names no scene, suggesting close ones."""
    close = difflib.get_close_matches(scene_id, list(known), n=3)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    return ArgumentError(
        f"no scene '{scene_id}' in this story.{hint}",
        [
            "Call story_overview to list every scene id, or write_scene to "
            "create this one."
        ],
        "unknown-scene",
    )


def unknown_region(
    region: str, declared: Sequence[str], planned: bool = False
) -> ArgumentError:
    """The error for a region id no scene declares, suggesting close ones.

    ``planned``: the skeleton (``against``) declares it -- the story lost it.
    """
    if planned:
        return ArgumentError(
            f"no region is declared on scene '{region}', but the skeleton "
            "declares one there: the story has lost it",
            [
                f"Read scene '{region}' in the skeleton with read_scene(path="
                "<the skeleton>) and pass its region to write_scene on "
                f"'{region}' in this story.",
            ],
            "unknown-region",
        )
    close = difflib.get_close_matches(region, list(declared), n=3)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    return ArgumentError(
        f"no region is declared on scene '{region}'.{hint}",
        [
            "A region's id is its entry scene's id: declare one with "
            "write_scene(region=...) on the entry, or pick an existing one "
            "(read_scene shows a scene's region)."
        ],
        "unknown-region",
    )


def _unparsed_scene(root: Path, scene_id: str, err: ContentError) -> Result:
    """A scene of a story that does not load, shown exactly as written."""
    written = raw_scenes(root)
    if scene_id not in written:
        raise unknown_scene(scene_id, list(written)) from err
    file, raw = written[scene_id]
    mine = [p for p in content_problems(err.problems) if p.get("scene") == scene_id]
    return {
        "ok": True,
        "path": str(root),
        "scene_id": scene_id,
        "file": file,
        "parses": not mine,
        "scene": raw,
        "problems": mine,
        "next_steps": [
            "The story does not load yet, so this is the scene as written, "
            "unchecked. Fix the fields its problems name and write it back with "
            "write_scene (pass the whole scene)."
            if mine
            else "This scene is fine; the story's problems are in other scenes "
            "(story_overview lists them)."
        ],
    }


def scene_detail(root: Path, scene_id: str, overlays: Sequence[Path]) -> Result:
    """One scene as authored, where it lives, and what leads to it."""
    try:
        story = stories.compose(root, overlays)
    except ContentError as err:
        if not root.is_dir():
            raise
        return _unparsed_scene(root, scene_id, err)
    if scene_id not in story.scenes:
        raise unknown_scene(scene_id, list(story.scenes))
    scene = story.scenes[scene_id]
    incoming = [
        choice_line(index, choice).replace(
            f"{index}: ", f"{_where(source_id, index)}: ", 1
        )
        for source_id, source in story.scenes.items()
        for index, choice in enumerate(source.choices)
        if choice.goto == scene_id
    ]
    result: Result = {
        "ok": True,
        "path": str(root),
        "scene_id": scene_id,
        "parses": True,
    }
    file = scene_files(root).get(scene_id)
    if file is not None:
        result["file"] = file
    result["scene"] = bundle_story(story)["scenes"][scene_id]
    if scene.art is not None and scene.art in story.art:
        result["art_text"] = story.art[scene.art]
    result["is_start"] = scene_id == story.start
    result["is_ending"] = not scene.choices
    result["linked_from"] = incoming[:LINKS_SHOWN]
    if len(incoming) > LINKS_SHOWN:
        result["linked_from_count"] = len(incoming)
    steps = [
        f"Scene '{choice.goto}' (choice {index}) is not written yet: write it "
        "with write_scene."
        for index, choice in enumerate(scene.choices)
        if choice.goto not in story.scenes
    ]
    steps.append(
        "To change this scene, call write_scene with the whole scene: "
        "fields you leave out are removed, and choice indices are positions in "
        "the list."
    )
    result["next_steps"] = steps
    return result
