"""Command-line entry point for nanorpg.

Resolves which story to play -- ``--story NAME-OR-PATH``, or an interactive
launcher menu of the bundled stories when no story is named -- loads it,
validates the graph loudly, then launches the play loop. Validation failures and
other content problems are reported and exit non-zero before any gameplay begins.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sized
from pathlib import Path

from nanorpg import __version__
from nanorpg.engine.analysis import (
    DEFAULT_MAX_STATES,
    analyze_story,
    format_findings,
    format_report,
    lint_story,
)
from nanorpg.engine.bundle import BUNDLE_SOURCE, write_bundle
from nanorpg.engine.extensions import QUIT_WORDS, build_addons
from nanorpg.engine.game import Game
from nanorpg.engine.graph import (
    DEFAULT_FORMAT,
    DEFAULT_LABELS,
    GRAPH_FORMATS,
    LABEL_MODES,
    write_graph,
)
from nanorpg.engine.input import parse_choice_number
from nanorpg.engine.loader import (
    DIRECTORY_SOURCE,
    discover_stories,
    load_any,
    merge_stories,
    story_title,
)
from nanorpg.engine.models import ContentError
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.replay import (
    Recorder,
    Replayer,
    ReplayError,
    read_recording,
    write_recording,
)
from nanorpg.engine.save import DEFAULT_SAVE_FILE
from nanorpg.engine.scaffold import write_scaffold
from nanorpg.engine.validator import validate

# Story formats the CLI accepts: directories and single-file bundles. Bundle is
# checked first so a `.nanostory` path is read as a file, not mistaken for a dir.
_SOURCES = (BUNDLE_SOURCE, DIRECTORY_SOURCE)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanorpg",
        description="Play a terminal choose-your-own-adventure story.",
    )
    parser.add_argument(
        "--story",
        type=Path,
        metavar="NAME-OR-PATH",
        help="a bundled story name (see --list) or a path to a story directory; "
        "omit to choose from a menu",
    )
    parser.add_argument(
        "--with",
        dest="overlays",
        type=Path,
        action="append",
        metavar="PATH",
        help="layer an expansion (a story directory or .nanostory bundle) onto "
        "--story; repeatable. Expansions add new scenes and append choices to "
        "existing ones.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="list the bundled stories, then exit",
    )
    parser.add_argument(
        "--new",
        type=Path,
        metavar="PATH",
        help="write a new, ready-to-play story directory at PATH, then exit "
        "(refuses a path that already holds anything)",
    )
    parser.add_argument(
        "--save",
        type=Path,
        metavar="PATH",
        help=f"save-file location (default: ./{DEFAULT_SAVE_FILE})",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable ANSI color (also honored via the NO_COLOR env var)",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="load and validate the story, report any problems, then exit",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="run a deep state-aware structural analysis of the story, then exit "
        "(reports soft-locks, dead choices, unreachable endings); implies --validate",
    )
    parser.add_argument(
        "--max-states",
        type=int,
        default=DEFAULT_MAX_STATES,
        metavar="N",
        help="ceiling on states explored by --check before it stops and warns of "
        f"a possibly-incomplete walk (default: {DEFAULT_MAX_STATES}). Raise it for "
        "a large story; cost grows roughly linearly in time and memory.",
    )
    parser.add_argument(
        "--export",
        type=Path,
        metavar="PATH",
        help="export the --story story to a single-file bundle at PATH, then exit",
    )
    parser.add_argument(
        "--graph",
        type=Path,
        metavar="PATH",
        help="write the --story story's scene graph to PATH for a visualizer "
        "(Graphviz or Mermaid), then exit",
    )
    parser.add_argument(
        "--graph-format",
        choices=sorted(GRAPH_FORMATS),
        default=DEFAULT_FORMAT,
        help=f"format written by --graph (default: {DEFAULT_FORMAT})",
    )
    parser.add_argument(
        "--graph-labels",
        choices=LABEL_MODES,
        default=DEFAULT_LABELS,
        help="what --graph writes in each node: the scene id alone, or the id "
        f"plus the start of its text (default: {DEFAULT_LABELS})",
    )
    parser.add_argument(
        "--record",
        type=Path,
        metavar="PATH",
        help="play normally, writing the path taken to PATH as a replayable "
        "recording of (scene, choice) steps",
    )
    parser.add_argument(
        "--replay",
        type=Path,
        metavar="PATH",
        help="drive play from a recording written by --record, then report "
        "whether it still reaches the ending it recorded (requires --story)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"nanorpg {__version__}",
    )
    return parser


def _plural(items: Sized) -> str:
    """The ``s`` that makes a count of ``items`` read correctly."""
    return "" if len(items) == 1 else "s"


def _resolve_story(arg: Path) -> Path:
    """Resolve ``--story`` to a path: an existing path, else a bundled name.

    An existing filesystem path always wins (a story directory or a
    ``.nanostory`` bundle file); otherwise the argument is matched against
    bundled story directory names. A miss is returned unchanged so ``load_any``
    raises a clear "cannot load" message.
    """
    if arg.exists():
        return arg
    for path in discover_stories():
        if path.name == str(arg):
            return path
    return arg


def _list_stories() -> int:
    """Print the bundled stories (name and title), then return an exit code."""
    stories = discover_stories()
    if not stories:
        print("nanorpg: no bundled stories found.", file=sys.stderr)
        return 2
    print("Bundled stories:")
    width = max(len(path.name) for path in stories)
    for path in stories:
        print(f"  {path.name:<{width}}  {story_title(path)}")
    return 0


def _new_story(path: Path) -> int:
    """Scaffold a new story at ``path``, then return an exit code."""
    try:
        write_scaffold(path)
    except ContentError as err:
        print(f"nanorpg: {err}", file=sys.stderr)
        return 2
    print(f"nanorpg: created a new story at {path}.")
    print(f"nanorpg: play it with: nanorpg --story {path}")
    return 0


def _select_story(
    stories: list[Path],
    renderer: Renderer,
    *,
    read: Callable[[str], str] | None = None,
) -> Path | None:
    """Run the launcher menu; return the chosen story dir, or ``None`` to quit."""
    # Resolve `input` lazily so it stays patchable (and injectable in tests).
    reader = input if read is None else read
    titles = [story_title(path) for path in stories]
    hint = "(type a number, or 'quit')"
    notice: str | None = None
    while True:
        renderer.render_menu("Choose a story", titles, hint=hint, notice=notice)
        try:
            raw = reader(renderer.prompt_text())
        except (EOFError, KeyboardInterrupt):
            return None
        token = raw.strip().lower()
        if token in QUIT_WORDS:
            return None
        index = parse_choice_number(token, len(stories))
        if index is not None:
            return stories[index]
        notice = f"Enter a number from 1 to {len(stories)}, or 'quit'."


def main(argv: list[str] | None = None) -> int:
    """Console entry point. Returns a process exit code."""
    args = _build_parser().parse_args(argv)

    if args.list:
        return _list_stories()

    if args.new is not None:
        return _new_story(args.new)

    if args.export is not None and args.story is None:
        print("nanorpg: --export requires --story", file=sys.stderr)
        return 2

    if args.graph is not None and args.story is None:
        print("nanorpg: --graph requires --story", file=sys.stderr)
        return 2

    if args.overlays and args.story is None:
        print("nanorpg: --with requires --story", file=sys.stderr)
        return 2

    if args.record is not None and args.replay is not None:
        print("nanorpg: --record and --replay cannot be combined", file=sys.stderr)
        return 2

    # A recording names the path, not the story it was played through, so the
    # story has to come from the command line (as it does for --export/--graph).
    if args.replay is not None and args.story is None:
        print("nanorpg: --replay requires --story", file=sys.stderr)
        return 2

    renderer = Renderer(color=False) if args.no_color else Renderer()

    if args.story is not None:
        story_path = _resolve_story(args.story)
    else:
        stories = discover_stories()
        if not stories:
            print("nanorpg: no bundled stories found.", file=sys.stderr)
            return 2
        chosen = _select_story(stories, renderer)
        if chosen is None:
            return 0
        story_path = chosen

    try:
        story = load_any(story_path, sources=_SOURCES)
        for overlay_arg in args.overlays or ():
            overlay = load_any(_resolve_story(overlay_arg), sources=_SOURCES)
            story = merge_stories(story, overlay)
        warnings = validate(story)
        # Resolve declared addons now so an unknown/misconfigured one is reported
        # alongside other content errors, before --validate/--check/play.
        addons = build_addons(story.addons)
    except ContentError as err:
        print(f"nanorpg: cannot load story at {story_path}:\n{err}", file=sys.stderr)
        return 2

    for warning in warnings:
        print(f"nanorpg: warning: {warning}", file=sys.stderr)

    if args.export is not None:
        try:
            write_bundle(story, args.export)
        except ContentError as err:
            print(f"nanorpg: could not export story:\n{err}", file=sys.stderr)
            return 2
        print(f"nanorpg: exported {story_path} to {args.export}.")
        return 0

    if args.graph is not None:
        try:
            write_graph(
                story,
                args.graph,
                fmt=args.graph_format,
                labels=args.graph_labels,
            )
        except ContentError as err:
            print(f"nanorpg: could not write graph:\n{err}", file=sys.stderr)
            return 2
        print(
            f"nanorpg: wrote a {args.graph_format} graph of {story_path} "
            f"to {args.graph}."
        )
        return 0

    if args.check:
        report = analyze_story(story, max_states=args.max_states)
        print(format_report(report))
        return 0 if report.ok else 1

    if args.validate:
        # The author lint reads the story alone, so --validate can afford it:
        # the deep, state-aware questions stay with --check and its walk.
        notes = lint_story(story)
        block = format_findings(notes)
        if block:
            print(block)
        print(
            f"nanorpg: {story_path} is valid "
            f"({len(warnings)} warning{_plural(warnings)}, "
            f"{len(notes)} lint note{_plural(notes)})."
        )
        return 0

    game = Game(story, renderer=renderer, save_path=args.save, addons=addons)

    # A recorder and a replayer are both just readers, so neither needs anything
    # from the loop; they are layered over the reader the game resolved.
    recorder: Recorder | None = None
    replayer: Replayer | None = None
    if args.replay is not None:
        try:
            replayer = Replayer(game, read_recording(args.replay))
        except ReplayError as err:
            print(f"nanorpg: cannot replay {args.replay}:\n{err}", file=sys.stderr)
            return 2
        game.read_line = replayer
    elif args.record is not None:
        recorder = Recorder(game, game.read_line)
        game.read_line = recorder

    try:
        game.run()
    except KeyboardInterrupt:
        print()
        return 130

    if replayer is not None:
        return _report_replay(replayer)
    if recorder is not None:
        return _save_recording(recorder, args.record)
    return 0


def _report_replay(replayer: Replayer) -> int:
    """Report how a finished replay compared with its recording."""
    problem = replayer.outcome()
    if problem is not None:
        print(f"nanorpg: replay diverged:\n{problem}", file=sys.stderr)
        return 1
    print("nanorpg: replay matched the recording.")
    return 0


def _save_recording(recorder: Recorder, path: Path) -> int:
    """Write what a finished session recorded, warning if the path is not straight."""
    broken = recorder.broken_at
    if broken is not None:
        print(
            f"nanorpg: warning: play rewound at step {broken} (undo, load or "
            "reset), so this is not a straight path and --replay will stop there.",
            file=sys.stderr,
        )
    recording = recorder.recording()
    try:
        write_recording(recording, path)
    except ReplayError as err:
        print(f"nanorpg: could not write recording:\n{err}", file=sys.stderr)
        return 2
    count = len(recording.steps)
    suffix = "" if count == 1 else "s"
    print(f"nanorpg: recorded {count} step{suffix} to {path}.")
    return 0
