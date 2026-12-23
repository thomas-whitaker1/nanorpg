"""The tool surface: thin, typed wrappers an agent calls by name.

Nothing here imports the ``mcp`` SDK. Every tool is an ordinary function that
returns a plain dict (the shape :mod:`nanorpg_mcp.results` defines), so the
surface is unit-testable without a transport, and :mod:`nanorpg_mcp.server`
does nothing but register :data:`TOOLS`.

Parameters are annotated with pydantic ``Field`` descriptions and ``Literal``
choices because that is what the SDK turns into each tool's JSON Schema -- the
schema is the documentation a small model actually reads, so every argument
says what it is and every fixed vocabulary is an enum rather than a free
string. The docstrings become the tool descriptions: each opens with when to
call the tool, because choosing the right tool is the first thing a model must
get right.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from nanorpg.engine.analysis import DEFAULT_MAX_STATES
from nanorpg.engine.bundle import bundle_story
from nanorpg.engine.extensions import ADDON_REGISTRY
from nanorpg.engine.graph import GRAPH_FORMATS
from nanorpg.engine.loader import merge_stories
from nanorpg.engine.models import Story
from nanorpg_mcp import resources, stories
from nanorpg_mcp.checking import run_check, verdict
from nanorpg_mcp.inputs import (
    ChoiceInput,
    GroupInput,
    InitialInput,
    ParagraphInput,
    RegionInput,
    SceneInput,
    TermInput,
)
from nanorpg_mcp.playtest import ARRIVALS_SHOWN, MAX_STEPS, Opening, play
from nanorpg_mcp.reading import overview, scene_detail, scene_files
from nanorpg_mcp.results import (
    ArgumentError,
    Result,
    guarded,
    resolve,
)
from nanorpg_mcp.scope import SCOPE_FILE_HELP, SCOPE_PREFIX_HELP, scope_for
from nanorpg_mcp.witnesses import generate_witnesses as generate_witness_file
from nanorpg_mcp.witnesses import repair_witnesses as repair_witness_file
from nanorpg_mcp.witnesses import save_witness as save_witness_file
from nanorpg_mcp.writing import (
    MAX_BATCH,
    SceneWrite,
    create_story,
    remove_scene,
    save_art,
    save_scene,
    save_scenes,
    update_meta,
)

__all__ = [
    "TOOLS",
    "ToolSpec",
    "check_story",
    "delete_scene",
    "export_story",
    "generate_witnesses",
    "get_reference",
    "graph_story",
    "new_story",
    "play_path",
    "preview_expansion",
    "read_scene",
    "repair_witnesses",
    "save_witness",
    "set_story_info",
    "story_overview",
    "write_art",
    "write_scene",
    "write_scenes",
]

# --------------------------------------------------------------------------- #
# Shared argument types
# --------------------------------------------------------------------------- #

PathArg = Annotated[
    str,
    Field(
        description=(
            "Path to the story: its directory (the folder holding meta.json) "
            "or a .nanostory bundle file. A relative path resolves against the "
            "server's working directory; every answer echoes the absolute path."
        )
    ),
]

OverlaysArg = Annotated[
    list[str] | None,
    Field(
        description=(
            "Optional expansion stories to layer on top first, in order "
            "(directories or .nanostory files). Omit for a plain story."
        )
    ),
]


def _paths(overlays: list[str] | None) -> list[Any]:
    """Resolve an optional overlay list."""
    return [resolve(overlay) for overlay in overlays or ()]


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #


def new_story(
    path: Annotated[
        str,
        Field(
            description=(
                "Directory to create the story in. Must not exist yet, or be an "
                "empty directory (an art/ folder already in it is kept)."
            )
        ),
    ],
    title: Annotated[
        str | None,
        Field(description="Optional story title (printable ASCII)."),
    ] = None,
    template: Annotated[
        Literal["starter", "blank", "expansion"],
        Field(
            description=(
                "'starter' (default): a small working story to learn from and "
                "replace. 'blank': no scenes; you write the start scene first. "
                "'expansion': an empty pack that layers onto the story in base."
            )
        ),
    ] = "starter",
    start: Annotated[
        str | None,
        Field(description="Blank template only: the start scene id (default 'start')."),
    ] = None,
    base: Annotated[
        str | None,
        Field(description="Expansion template only: path of the story to expand."),
    ] = None,
) -> Result:
    """Start here for a new story: create a story folder to write into.

    The default starter is a small working story (scenes porch, cellar, home:
    a pickup, a gated choice, two endings) that passes check_story -- read it
    to see the format, then replace it. 'blank' starts empty; 'expansion'
    starts an add-on pack for an existing story. Refuses a path that already
    holds files (an art/ folder drawn first is fine, and kept). The answer
    lists the starter's scene ids and the next steps.
    """
    return guarded(
        lambda: create_story(
            resolve(path),
            title,
            template,
            start,
            resolve(base) if base is not None else None,
        )
    )


#: generate_witnesses' default budget: a couple of minutes on a large story.
#: From nothing, a story of 840 scenes spends about 240,000.
GENERATE_PLAYS = 400_000

PrefixArg = Annotated[str | None, Field(description=SCOPE_PREFIX_HELP)]

FilesArg = Annotated[list[str] | None, Field(description=SCOPE_FILE_HELP)]

PageArg = Annotated[
    int | None,
    Field(
        ge=1,
        description=(
            "Optional page number (from 1) when the answer is too long for one "
            "page; the answer says how many pages there are. Omit for page 1."
        ),
    ),
]


def story_overview(
    path: PathArg,
    overlays: OverlaysArg = None,
    prefix: PrefixArg = None,
    files: FilesArg = None,
    show: Annotated[
        Literal["all", "scenes", "keys"] | None,
        Field(
            description=(
                "'all': the story's header (title, terms, groups, art), scenes "
                "and keys -- the default for the whole story. 'scenes': only "
                "the scene list -- the default with prefix or files. 'keys': "
                "only the flags, items and vars with their setters and readers "
                "-- with prefix/files, the part's local key listing: each "
                "key's setters and readers inside the part, those elsewhere "
                "counted by scene-id prefix (by file when you passed files), "
                "and local=true when nothing outside the part sets or reads "
                "it. For one key in full, pass key."
            )
        ),
    ] = None,
    page: PageArg = None,
    key: Annotated[
        str | None,
        Field(
            description=(
                "Optional: one flag, item or var name -- the answer is then just "
                "that key, with every scene#choice that sets or reads it, "
                "anywhere in the story."
            )
        ),
    ] = None,
) -> Result:
    """Map an existing story: every scene, where it leads, and its state.

    Call this first when opening a story you did not just create. Lists each
    scene's id, file, opening words and choices (index: label -> target, with
    [when]/[if]/[once]/[effect] markers), every flag/item/var with the choices that
    set and read it (as scene#choice), the art ids, and the quick check's
    problems. Works mid-draft: links to unwritten scenes are listed in
    next_steps, not refused. On a large story pass prefix and/or files to see
    only your part: its scenes, the keys they set or read, and its problems.
    A story too large to list at once answers with a summary (scenes per file
    and per prefix) until you narrow it or ask for a page.
    """
    return guarded(
        lambda: overview(
            resolve(path), _paths(overlays), prefix, files, show, page, key
        )
    )


def read_scene(
    path: PathArg,
    scene_id: Annotated[str, Field(description="Id of the scene to read.")],
    overlays: OverlaysArg = None,
) -> Result:
    """Read one scene exactly as authored, before you change it.

    Returns the scene in the same shape write_scene takes -- its region
    declaration and conditional paragraphs included, so a skeleton stub's
    region can be passed back to write_scene unchanged -- the file it lives
    in, its art, whether it is the start or an ending, and every choice that
    links to it (linked_from, as scene#choice). An unknown id suggests close
    matches. To see which paragraphs show in a given state, play a route to
    the scene with play_path (paragraphs_shown).
    """
    return guarded(lambda: scene_detail(resolve(path), scene_id, _paths(overlays)))


DirArg = Annotated[
    str,
    Field(
        description=(
            "Path to the story directory (the folder holding meta.json). A "
            "relative path resolves against the server's working directory."
        )
    ),
]

BaseArg = Annotated[
    str | None,
    Field(
        description=(
            "Only when path is an expansion pack: the story it layers onto, so "
            "the write is checked against the merged story. Omit otherwise."
        )
    ),
]


def _base(base: str | None) -> Any:
    """Resolve an optional base story path."""
    return resolve(base) if base is not None else None


def write_scene(
    path: DirArg,
    scene_id: Annotated[
        str,
        Field(
            description=(
                "Id of the scene to create or replace, e.g. 'forest_gate'. "
                "Other scenes' choices link here by this id."
            )
        ),
    ],
    text: Annotated[
        str,
        Field(
            description=(
                "What the player reads in this scene. Printable ASCII only; "
                "use a newline character for a line break. In an expansion "
                "pack, '' on a base scene keeps the base text."
            )
        ),
    ],
    choices: Annotated[
        list[ChoiceInput] | None,
        Field(
            description=(
                "The choices offered, in order; each needs a label and a goto. "
                "Omit or pass [] to make this scene an ending (the screen marks "
                "an ending ~ THE END ~ by itself)."
            )
        ),
    ] = None,
    paragraphs: Annotated[
        list[ParagraphInput] | None,
        Field(
            description=(
                "Optional extra paragraphs, each shown after the text only "
                "while its 'if' holds -- e.g. an NPC reacting to an earlier "
                "choice, instead of a second near-copy of this scene. In "
                "order; in an expansion pack they are appended after the "
                "base scene's."
            )
        ),
    ] = None,
    art: Annotated[
        str | None,
        Field(description="Optional art id to show above the text (see write_art)."),
    ] = None,
    file: Annotated[
        str | None,
        Field(
            description=(
                "New scenes only: which scene file to put it in, e.g. 'act2' "
                "(scenes/act2.json). Usually omit it: a new scene whose id "
                "extends an existing one's (e2_yard_win after e2_yard) joins "
                "that scene's file; otherwise it goes in the story's only "
                "file, or beside the start scene."
            )
        ),
    ] = None,
    base: BaseArg = None,
    region: Annotated[
        RegionInput | None,
        Field(
            description=(
                "Only in a story whose check mode is 'regions': make this "
                "scene the entry of a region -- the scenes reachable from here "
                "before its exits -- proved as one unit. When filling in a "
                "skeleton's stub, omit it: the stub's region is kept. Omit it "
                "too for a scene that is not a region's entry."
            )
        ),
    ] = None,
    remove_region: Annotated[
        bool,
        Field(
            description=(
                "True to drop the region this scene declares. Without it, a "
                "scene rewritten with no region keeps the one it had (the "
                "answer lists 'region' under kept)."
            )
        ),
    ] = False,
    labels: Annotated[
        list[str] | None,
        Field(
            description=(
                "Instead of choices: keep this scene's current choices -- "
                "goto, if, when, effect, once, locked -- and give them these "
                "labels, one per choice in order (the count must match; "
                "read_scene lists them). The way to fill in a skeleton stub "
                "without retyping its choices. Not with choices. Only the "
                "choices are kept: pass paragraphs and art again if the scene "
                "has them."
            )
        ),
    ] = None,
) -> Result:
    """Create a scene, or replace one, with the whole scene you pass.

    The main writing tool. Pass the complete scene each time: fields you omit
    are removed (the answer lists them under dropped, with their old values)
    -- except region: a scene's region is kept unless you pass region or
    remove_region (read_scene first when changing one). To keep a
    scene's choices and change only their labels (filling in a stub), pass
    labels instead of choices. If the scene itself is malformed, nothing is
    saved: ok is false and each problem has a fix. Otherwise saved is true
    and problems lists only this scene's issues. A goto may name a scene you
    have not written yet -- that is normal; it is listed under
    story.unwritten_scenes and next_steps for you to write next. For several
    scenes that link to each other, write_scenes saves them in one call.
    """
    raw = _raw_scene(text, choices, paragraphs, art, region)
    return guarded(
        lambda: save_scene(
            resolve(path),
            scene_id,
            raw,
            file,
            _base(base),
            remove_region,
            labels,
        )
    )


def _raw_scene(
    text: str,
    choices: list[ChoiceInput] | None,
    paragraphs: list[ParagraphInput] | None,
    art: str | None,
    region: RegionInput | None,
) -> dict[str, Any]:
    """A scene as its file holds it, from the write tools' typed fields."""
    raw: dict[str, Any] = {"text": text}
    if paragraphs:
        raw["paragraphs"] = [dict(paragraph) for paragraph in paragraphs]
    if art is not None:
        raw["art"] = art
    if choices:
        raw["choices"] = [dict(choice) for choice in choices]
    if region is not None:
        raw["region"] = dict(region)
    return raw


def write_scenes(
    path: DirArg,
    scenes: Annotated[
        list[SceneInput],
        Field(
            min_length=1,
            max_length=MAX_BATCH,
            description=(
                "The scenes to write, each an object with write_scene's "
                "arguments: scene_id and text, plus choices (or labels), "
                "paragraphs, art, file, region or remove_region as needed. "
                f"At most {MAX_BATCH}; each scene once."
            ),
        ),
    ],
    base: BaseArg = None,
) -> Result:
    """Write several scenes in one call: all are checked, then saved together.

    Use it for scenes that link to each other -- a region's entry and its
    inner scenes, a chain of beats -- so no one sees links to scenes not
    written yet in between. Each scene works as in write_scene (omitted
    fields are removed, a region is kept, labels relabels its choices). If
    any scene is malformed, nothing is saved: ok is false and the problems
    name each scene. Otherwise every scene is saved, scenes lists what was
    done to each, and problems lists only the written scenes' issues.
    """

    def run() -> Result:
        writes = [
            SceneWrite(
                entry["scene_id"],
                _raw_scene(
                    entry["text"],
                    entry.get("choices"),
                    entry.get("paragraphs"),
                    entry.get("art"),
                    entry.get("region"),
                ),
                entry.get("file"),
                tuple(entry["labels"]) if "labels" in entry else None,
                entry.get("remove_region", False),
            )
            for entry in scenes
        ]
        return save_scenes(resolve(path), writes, _base(base))

    return guarded(run)


def delete_scene(
    path: DirArg,
    scene_id: Annotated[
        str | list[str],
        Field(
            description=(
                "Id of the scene to delete, or a list of ids to delete several "
                "at once (if any id is wrong, nothing is deleted)."
            )
        ),
    ],
    base: BaseArg = None,
) -> Result:
    """Delete a scene, or several, from their files (not the start scene).

    To delete the start scene, first move the start with set_story_info. Any
    choice that still leads to a deleted scene shows up under
    story.unwritten_scenes, so you can repoint it or write the scene again.
    """
    return guarded(lambda: remove_scene(resolve(path), scene_id, _base(base)))


def write_art(
    path: DirArg,
    art_id: Annotated[
        str,
        Field(
            description=(
                "Art name: letters, digits, '_' or '-'. Saved as "
                "art/<art_id>.txt; a scene shows it by setting art to this name."
            )
        ),
    ],
    text: Annotated[
        str,
        Field(
            description=(
                "The ASCII picture, one line per row. Printable ASCII only; "
                "keep lines within 70 columns."
            )
        ),
    ],
    base: BaseArg = None,
) -> Result:
    """Create or replace an ASCII-art picture a scene can show above its text.

    Art can be written before the scene that shows it.
    """
    return guarded(lambda: save_art(resolve(path), art_id, text, _base(base)))


def set_story_info(
    path: DirArg,
    title: Annotated[str | None, Field(description="New story title.")] = None,
    start: Annotated[
        str | None, Field(description="Id of the scene the story starts in.")
    ] = None,
    addons: Annotated[
        list[str | dict[str, Any]] | None,
        Field(
            description=(
                "Replaces the list of engine addons to enable: "
                + ", ".join(repr(name) for name in sorted(ADDON_REGISTRY))
                + ". The status bar takes options as an object, e.g. "
                '{"name": "status", "vars": ["gold"], "items": true, '
                '"flags": {"has_map": "map"}} -- vars and flags are each a list '
                "of names or a name -> label map (flags show while set). Pass "
                "[] to enable none."
            )
        ),
    ] = None,
    base: BaseArg = None,
    initial: Annotated[
        InitialInput | None,
        Field(
            description=(
                "Replaces what the player starts with: flags set, items held, "
                "and starting var values. Pass {} to start with nothing."
            )
        ),
    ] = None,
    terms: Annotated[
        dict[str, TermInput] | None,
        Field(
            description=(
                "Replaces the story's terms: words in text that depend on "
                'state. Maps a name to its cases, e.g. {"title": {"cases": '
                '[{"if": {"all": ["knighted"]}, "text": "Sir"}], '
                '"else": "traveller"}}; scene text, paragraphs, labels and '
                "locked hints then write {title}. Pass {} to remove them all."
            )
        ),
    ] = None,
    groups: Annotated[
        dict[str, GroupInput] | None,
        Field(
            description=(
                "Replaces the story's exclusive groups: sets of flags (or "
                'items) of which at most one is ever set, e.g. {"spouse": '
                '{"flags": ["wed_anna", "wed_bert"]}}; add "exactly_one": true '
                "when one is always set. The checks prove each group holds and "
                "use it to rule out impossible states. Pass {} to remove them."
            )
        ),
    ] = None,
    check: Annotated[
        Literal["whole", "regions"] | None,
        Field(
            description=(
                "How a full check proves the story. 'whole' (the default) "
                "plays every reachable state -- right for most stories. "
                "'regions' is for a story too large for that: it proves it "
                "scene by scene and region by region instead (see "
                "get_reference('check-cost'))."
            )
        ),
    ] = None,
    refrains: Annotated[
        list[str] | None,
        Field(
            description=(
                "Replaces the story's refrains: passages it repeats on purpose "
                "(a chorus, a letter quoted again later), which the "
                "repeated-prose check then leaves out. Each is the words as "
                'written in the scenes, e.g. ["Men find somewhere else to '
                'stand when you pass."]. Pass [] to remove them.'
            )
        ),
    ] = None,
    order: Annotated[
        int | None,
        Field(
            ge=0,
            description=(
                "Where the story is listed when it is installed among the "
                "bundled stories: 1 is listed first, and stories without an "
                "order come after every story that has one, by folder name. "
                "Play and the checks ignore it. Pass 0 to remove it."
            ),
        ),
    ] = None,
) -> Result:
    """Change the story's title, start scene, addons, starting state, terms,
    groups, check mode, refrains or launcher order.

    Only the arguments you pass change; the answer names them (changed) and
    every field meta.json now has (now_set; story_overview shows the values). After a
    change to refrains, silenced lists the repeated-prose warnings it removed:
    make sure each repeat is meant. Addon names and options, the starting
    state, the terms and the groups are checked before anything is written.
    """
    return guarded(
        lambda: update_meta(
            resolve(path),
            title,
            start,
            addons,
            _base(base),
            dict(initial) if initial is not None else None,
            {name: dict(term) for name, term in terms.items()}
            if terms is not None
            else None,
            {name: dict(group) for name, group in groups.items()}
            if groups is not None
            else None,
            check,
            refrains,
            order,
        )
    )


def check_story(
    path: PathArg,
    depth: Annotated[
        Literal["quick", "full"],
        Field(
            description=(
                "'quick' (default): instant -- parsing, links, unreachable "
                "scenes, and the author lint (in a 'regions' story, also every "
                "scene's total-choices proof and each region's declaration). "
                "'full': also proves the story can be played: a 'whole' story "
                "by playing every reachable state; a 'regions' story region by "
                "region, plus a replayed route to every scene and ending."
            )
        ),
    ] = "quick",
    overlays: OverlaysArg = None,
    max_states: Annotated[
        int,
        Field(
            ge=1,
            description=(
                "Full depth only: cap on states explored before stopping "
                f"(default {DEFAULT_MAX_STATES}; each million states costs "
                "about 1.5 s) -- the whole walk's, each region walk's, and "
                "the reachability search's in total. Raise it only if the "
                "result says it was truncated."
            ),
        ),
    ] = DEFAULT_MAX_STATES,
    region: Annotated[
        str | None,
        Field(
            description=(
                "Check just this region (the id of its entry scene) -- fast, "
                "and the way to work on one part of a large story: its "
                "declaration, its walk from every arrival state, whether its "
                "scenes can be reached, and with against its stub contract. "
                "Works while other parts of the story are unwritten. It always "
                "walks the region (depth does not apply). Omit to check the "
                "whole story."
            )
        ),
    ] = None,
    against: Annotated[
        str | None,
        Field(
            description=(
                "'regions' stories only: path of a skeleton story whose regions "
                "are stub contracts. Each region of this story must have "
                "exactly the outcomes (exit and net effect, per arrival state) "
                "of the skeleton's region with the same id. Omit for no "
                "comparison."
            )
        ),
    ] = None,
    witnesses: Annotated[
        list[str] | None,
        Field(
            description=(
                "'regions' stories only: witness files (or directories of "
                "them) holding known routes, replayed to confirm what they "
                'reach: {"nanorpg_witnesses": 1, "routes": {"<label>": '
                "[choice indices from the start]}}. Omit to use the story's "
                "own witnesses.json (or witnesses/ directory) when it has one."
            )
        ),
    ] = None,
    prefix: PrefixArg = None,
    files: FilesArg = None,
    page: PageArg = None,
) -> Result:
    """Check a story and list every problem, each with a fix.

    Call it after edits. 'quick' is instant and catches broken JSON fields,
    links to missing scenes, missing art, orphan scenes, and silent mistakes
    (a flag read but never set...). Run 'full' before calling a story done: it
    proves the story can be finished and that nothing strands the player, and
    gives routes: choices reaching an ending, ready for play_path (the shortest
    ones, when there are many; play_path's to= reaches any other).
    How 'full' proves it depends on the story's check mode (mode in the
    answer): 'whole' plays every reachable state; 'regions' (a large story)
    proves each region and replays a route to every scene -- regions lists
    any region not proven, reachability counts what was confirmed, and a
    problem may carry the state it was found in and the route there. On a
    large story pass region=<entry scene id> to check one region alone, and
    prefix and/or files to see only your part's problems (the check is the
    same). verdict is clean, warnings, or errors; for a part, it is the part's
    own, and verdict_elsewhere is the rest of the story's. Fix errors first.
    """
    return guarded(
        lambda: run_check(
            resolve(path),
            _paths(overlays),
            depth,
            max_states,
            region,
            resolve(against) if against is not None else None,
            [resolve(w) for w in witnesses] if witnesses is not None else None,
            prefix,
            files,
            page,
        )
    )


def play_path(
    path: PathArg,
    choices: Annotated[
        list[Annotated[int, Field(ge=0)]] | None,
        Field(
            max_length=MAX_STEPS,
            description=(
                "Choice indices to take in order, from the start scene. Each is "
                "the index shown before a choice (0 is the first authored "
                "choice), not its on-screen number. Omit to see the start scene."
            ),
        ),
    ] = None,
    overlays: OverlaysArg = None,
    to: Annotated[
        str | None,
        Field(
            description=(
                "Optional scene id to play to first: a route there is found "
                "for you (from the story's witnesses, else by search) and "
                "returned as route_to; choices then continue from that scene. "
                "The way to read a scene deep in a large story."
            )
        ),
    ] = None,
    from_scene: Annotated[
        str | None,
        Field(
            description=(
                "Optional: start in this scene instead of at the story's "
                "start, in the state you pass as state -- for reading a part "
                "while scenes before it are being rewritten. Unwritten scenes "
                "play as endings. Not with to or from_region."
            )
        ),
    ] = None,
    state: Annotated[
        InitialInput | None,
        Field(
            description=(
                "With from_scene: the player's state there -- flags set, items "
                'held, var values, e.g. {"flags": ["met_king"], "vars": '
                '{"gold": 3}}. Anything not named is unset (a var is 0). Omit '
                "for nothing set."
            )
        ),
    ] = None,
    from_region: Annotated[
        str | None,
        Field(
            description=(
                "Optional: start at this region's entry scene (its id), in one "
                "of the states the region is checked from -- every way the "
                "player can arrive, as far as the region's reads tell. The "
                f"answer's opening.arrivals lists the first {ARRIVALS_SHOWN}. "
                "Not with to or "
                "from_scene."
            )
        ),
    ] = None,
    arrival: Annotated[
        int | None,
        Field(
            ge=0,
            description=(
                "With from_region: which arrival state to start in, by its "
                "number in opening.arrivals (default 0)."
            ),
        ),
    ] = None,
) -> Result:
    """Play the story along a list of choices and see what the player sees.

    Replays from the start every call -- or, with from_scene (and state) or
    from_region (and arrival), from a scene in a state you pick, so a part
    can be read while the scenes before it change; such a play says it is
    not a witness. Returns each step taken (scene, choice,
    what it changed, paragraphs_shown: which of the scene's paragraphs showed)
    and 'now': the scene play stands in, the paragraphs showing, the choices
    on offer, the ones hidden and why (e.g. 'needs item(s) key'), the whole
    state, and the exact screen the player sees. A long route lists its early
    steps one line each. If a choice is not on offer, play stops there and
    says why. check_story with depth='full' gives a ready-made route to every
    ending.
    """
    opening = (
        Opening(
            from_scene,
            dict(state) if state is not None else None,
            from_region,
            arrival,
        )
        if (from_scene, state, from_region, arrival) != (None,) * 4
        else None
    )
    return guarded(
        lambda: play(resolve(path), choices or [], _paths(overlays), to, opening)
    )


WitnessFileArg = Annotated[
    str | None,
    Field(
        description=(
            "Witness file name in the story's directory (default "
            "witnesses.json, the file check_story uses unasked)."
        )
    ),
]


def save_witness(
    path: DirArg,
    label: Annotated[
        str,
        Field(
            description=(
                "Name for the route: the id of the ending (or scene) it reaches "
                "reads well. An existing route of that name is replaced."
            )
        ),
    ],
    choices: Annotated[
        list[Annotated[int, Field(ge=0)]],
        Field(
            max_length=MAX_STEPS,
            description=(
                "The route: choice indices from the start, as play_path takes "
                "them (play_path's route_to plus your own choices)."
            ),
        ),
    ],
    file: WitnessFileArg = None,
) -> Result:
    """Save a route as a witness, so every later check replays it as proof.

    In a 'regions' story, check_story proves a scene or ending reachable by
    replaying a route to it; save the routes it could not find itself (an
    unconfirmed-* problem). The route is replayed first and saved only if the
    game takes every step.
    """
    return guarded(lambda: save_witness_file(resolve(path), label, choices, file))


def repair_witnesses(
    path: DirArg,
    file: WitnessFileArg = None,
    dry_run: Annotated[
        bool,
        Field(
            description=(
                "True: report what would be repaired without saving anything. "
                "The file is shared by every author, so look first if unsure."
            )
        ),
    ] = False,
) -> Result:
    """Repair the story's witness routes after scenes they pass through changed.

    Filling a stub with real scenes changes how many choices a route takes
    through it, so recorded routes stop replaying (witness-broken problems,
    or a route that now ends somewhere else). This re-routes each one through
    the new scenes, keeping the rest of the route, and saves the file. Routes
    it cannot repair are listed under still_broken.
    """
    return guarded(lambda: repair_witness_file(resolve(path), file, dry_run))


def generate_witnesses(
    path: DirArg,
    file: WitnessFileArg = None,
    dry_run: Annotated[
        bool,
        Field(
            description=("True: report what the search finds without saving anything.")
        ),
    ] = False,
    max_plays: Annotated[
        int,
        Field(
            ge=1000,
            description=(
                "The most simulated plays and search steps to spend (about a "
                "millisecond each). The default answers within a few minutes "
                "on a large story; past it the answer says so."
            ),
        ),
    ] = GENERATE_PLAYS,
    fresh: Annotated[
        bool,
        Field(
            description=(
                "True: start from nothing -- ignore the routes already in the "
                "file and replace them all with what this search finds "
                "(hand-saved routes included); the answer names the labels "
                "it found no route under again (dropped). False (the "
                "default) keeps every route and adds new ones."
            )
        ),
    ] = False,
) -> Result:
    """Find witness routes for a 'regions' story, and save them.

    Plays the story in the real game, from the start, searching for a route to
    every scene and choice that no saved witness reaches yet, and adds the
    routes it finds to the witness file (keeping every route already there,
    unless fresh).
    Use it for the unconfirmed-* problems of check_story. It is repeatable --
    the same story gives the same routes -- and can take a minute on a large
    story (max_plays bounds it). What it could not reach is listed under
    unconfirmed.
    """
    return guarded(
        lambda: generate_witness_file(resolve(path), file, dry_run, max_plays, fresh)
    )


def get_reference(
    topic: Annotated[
        resources.TopicName,
        Field(
            description=(
                "Which section to read. 'overview' explains the format and lists "
                "every topic with a one-line summary."
            )
        ),
    ] = "overview",
) -> Result:
    """Read one section of the story-format reference or the craft guide.

    Format topics: meta, addons, terms, scenes, paragraphs, choices,
    conditions, effects, state, art, endings, example (a whole small story).
    Craft topics: workflow, beats, branching, state-design, gating,
    ending-design, check-cost, regions, prose, expansions, checklist. Start with
    'overview' if unsure.
    """

    def run() -> Result:
        text = resources.reference(topic)
        result: Result = {"ok": True, "topic": topic, "text": text}
        if _CLI_FLAG.search(text):
            result["note"] = _CLI_NOTE
        result["next_steps"] = []
        return result

    return guarded(run)


#: A command-line flag a reference section may mention.
_CLI_FLAG = re.compile(
    r"--(new|validate|check|region|against|witness|with|graph|export|record"
    r"|replay|story|max-states)\b"
)

#: The reference and guide are written for the command line as well; an agent
#: with only this server needs each flag mapped to the tool that does its job.
_CLI_NOTE = (
    "This text also describes the nanorpg command line. With this server: "
    "--new is new_story; --validate is check_story depth='quick'; --check is "
    "check_story depth='full' (--max-states is its max_states, --region ID its "
    "region, --against PATH its against, --witness FILE its witnesses); "
    "--check-mode is set_story_info(check=...); --with PACK is "
    "the overlays argument; --graph is graph_story; --export is export_story; "
    "--record/--replay are play_path with a list of choice indices."
)


def graph_story(
    path: PathArg,
    fmt: Annotated[
        Literal["mermaid", "dot"],
        Field(description="'mermaid' (default) or 'dot' (Graphviz)."),
    ] = "mermaid",
    labels: Annotated[
        Literal["id", "text"],
        Field(description="'id': scene ids only. 'text': id plus opening words."),
    ] = "id",
    overlays: OverlaysArg = None,
    prefix: PrefixArg = None,
    files: FilesArg = None,
) -> Result:
    """Draw the scene graph as Mermaid or Graphviz text, for a picture of it.

    Marks the start, endings and unreachable scenes, and whether each link is
    free, gated by a condition, or one-shot. With prefix/files, only that
    part is drawn: each scene a link leaves the part for is drawn too, dotted,
    without its own links. For reading a story's structure as text,
    story_overview is usually more useful.
    """

    def run() -> Result:
        base = resolve(path)
        story = stories.load(base, _paths(overlays))
        answer: Result = {"ok": True, "path": str(base), "format": fmt}
        part = _part(answer, base, overlays, story, prefix, files)
        answer["graph"] = GRAPH_FORMATS[fmt](story, labels, part)
        answer["next_steps"] = []
        return answer

    return guarded(run)


def export_story(
    path: PathArg,
    overlays: OverlaysArg = None,
    prefix: PrefixArg = None,
    files: FilesArg = None,
) -> Result:
    """Return a story -- every scene, choice and art file -- as one object.

    The .nanostory bundle shape. Use it to capture a story with expansions
    layered in, or to hand a story to something that wants one payload. With
    prefix/files, only that part's scenes and the art they show: its links
    out are listed under links_out (the part alone is not a playable story).
    To read a story while editing it, story_overview and read_scene are
    smaller.
    """

    def run() -> Result:
        base = resolve(path)
        story = stories.load(base, _paths(overlays))
        answer: Result = {"ok": True, "path": str(base)}
        part = _part(answer, base, overlays, story, prefix, files)
        if part is not None:
            scenes = {sid: story.scenes[sid] for sid in sorted(part)}
            shown = {s.art for s in scenes.values() if s.art is not None}
            art = {name: text for name, text in story.art.items() if name in shown}
            answer["links_out"] = sorted(
                {c.goto for s in scenes.values() for c in s.choices} - set(scenes)
            )
            story = replace(story, scenes=scenes, art=art)
        answer["bundle"] = bundle_story(story)
        answer["next_steps"] = []
        return answer

    return guarded(run)


def _part(
    answer: Result,
    base: Path,
    overlays: list[str] | None,
    story: Story,
    prefix: str | None,
    files: list[str] | None,
) -> frozenset[str] | None:
    """The scenes ``prefix``/``files`` pick (``None`` when neither is given),
    noted in ``answer``. Picking no scene is an argument error."""
    if prefix is None and not files:
        return None
    located = scene_files(base)
    for overlay in _paths(overlays):
        for scene_id, file in scene_files(overlay).items():
            located.setdefault(scene_id, str(overlay / file))
    scope = scope_for(story, located, prefix, files)
    if not scope.scenes:
        raise ArgumentError(
            "no scene matches that prefix and files",
            ["Call story_overview to list the scene ids and files."],
        )
    answer["part"] = scope.describe()
    return scope.scenes


def preview_expansion(
    path: PathArg,
    overlays: Annotated[
        list[str],
        Field(
            min_length=1,
            description="The expansion stories to layer on, in order.",
        ),
    ],
) -> Result:
    """See what layering expansions onto a base story would change.

    Merging is append-only: a scene new to the base is added; a scene the base
    already has is patched -- the expansion's choices are appended after the
    base's, so existing choice indices never shift. Reports which scene ids each
    side added versus patched, and checks the merged story (so a link from the
    base into an expansion is verified even though neither layer can check it
    alone).
    """

    def run() -> Result:
        base = resolve(path)
        merged = stories.read(base)
        added: set[str] = set()
        patched: set[str] = set()
        patches: list[str] = []
        for overlay in _paths(overlays):
            layer = stories.read(overlay)
            patches.extend(f"adds term {{{term.name}}}" for term in layer.terms)
            for scene_id, scene in layer.scenes.items():
                if scene_id not in merged.scenes:
                    added.add(scene_id)
                    continue
                patched.add(scene_id)
                first = len(merged.scenes[scene_id].choices)
                patches.extend(
                    f"{scene_id}#{first + offset}: appends {choice.label!r} -> "
                    f"{choice.goto}"
                    for offset, choice in enumerate(scene.choices)
                )
                first = len(merged.scenes[scene_id].paragraphs)
                patches.extend(
                    f"{scene_id}: appends paragraph {first + offset}"
                    for offset in range(len(scene.paragraphs))
                )
                if scene.text:
                    patches.append(f"{scene_id}: replaces the text")
                if scene.art is not None:
                    patches.append(f"{scene_id}: replaces the art")
            merged = merge_stories(merged, layer)
        problems = stories.quick_problems(merged)
        return {
            "ok": True,
            "path": str(base),
            "added_scenes": sorted(added),
            "patched_scenes": sorted(patched),
            "patches": patches,
            "verdict": verdict(problems),
            "problems": problems,
            "next_steps": [
                "Run check_story with these overlays and depth='full' to walk "
                "the merged story."
            ],
        }

    return guarded(run)


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ToolSpec:
    """A tool and the behavior hints a client shows for it.

    ``read_only`` tools touch nothing; ``destructive`` ones may overwrite or
    delete the author's files; ``idempotent`` ones leave the same result if
    repeated. Kept beside the functions, with no SDK type, so a test can
    assert the hints without a transport.
    """

    fn: Callable[..., Result]
    title: str
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True


#: Every tool, in the order a client lists them: the authoring loop first.
TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        new_story,
        "Create a new story",
        read_only=False,
        idempotent=False,
    ),
    ToolSpec(story_overview, "Map a story"),
    ToolSpec(read_scene, "Read one scene"),
    ToolSpec(write_scene, "Write a scene", read_only=False, destructive=True),
    ToolSpec(
        write_scenes, "Write several scenes at once", read_only=False, destructive=True
    ),
    ToolSpec(
        delete_scene,
        "Delete a scene",
        read_only=False,
        destructive=True,
        idempotent=False,
    ),
    ToolSpec(write_art, "Write ASCII art", read_only=False, destructive=True),
    ToolSpec(
        set_story_info,
        "Set title, start or addons",
        read_only=False,
        destructive=True,
    ),
    ToolSpec(check_story, "Check a story for problems"),
    ToolSpec(play_path, "Play a route"),
    ToolSpec(
        save_witness,
        "Save a witness route",
        read_only=False,
        destructive=True,
    ),
    ToolSpec(
        repair_witnesses,
        "Repair witness routes",
        read_only=False,
        destructive=True,
    ),
    ToolSpec(
        generate_witnesses,
        "Find witness routes",
        read_only=False,
        destructive=True,
    ),
    ToolSpec(get_reference, "Read the reference"),
    ToolSpec(graph_story, "Draw the scene graph"),
    ToolSpec(export_story, "Export a story as one bundle"),
    ToolSpec(preview_expansion, "Preview layering expansions"),
)
