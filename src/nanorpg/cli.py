"""Command-line entry point for nanorpg.

Resolves which story to play -- ``--story NAME-OR-PATH``, or an interactive
launcher menu of the bundled stories when no story is named -- loads it,
validates the graph loudly, then launches the play loop. Validation failures and
other content problems are reported and exit non-zero before any gameplay begins.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Callable, Sized
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from nanorpg import __version__
from nanorpg.engine.analysis import (
    DEFAULT_MAX_STATES,
    WalkProgress,
    analyze_story,
    format_findings,
    format_report,
    lint_story,
)
from nanorpg.engine.analysis.contracts import as_contract
from nanorpg.engine.analysis.cover import cover
from nanorpg.engine.analysis.regions import declared_regions, region_scenes
from nanorpg.engine.analysis.repair import needs_repair, repair_route
from nanorpg.engine.analysis.totality import relying_on_regions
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
from nanorpg.engine.models import CHECK_MODES, ContentError, Story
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
from nanorpg.engine.witness import (
    WitnessError,
    format_witnesses,
    read_witnesses,
    story_witnesses,
)

# Story formats the CLI accepts: directories and single-file bundles. Bundle is
# checked first so a `.nanostory` path is read as a file, not mistaken for a dir.
_SOURCES = (BUNDLE_SOURCE, DIRECTORY_SOURCE)


# A state budget: a whole number, optionally scaled by k (thousand) or M
# (million), either case -- "2000000", "500k", "2M", "1.5m".
_BUDGET = re.compile(r"(\d+(?:\.\d+)?)([km]?)", re.IGNORECASE)
_SCALE = {"": 1, "k": 1_000, "m": 1_000_000}


def _state_budget(text: str) -> int:
    """An argparse type for ``--max-states``: a count of at least 1, k/M allowed."""
    match = _BUDGET.fullmatch(text.strip())
    if match is None:
        raise argparse.ArgumentTypeError(
            f"expected a number of states such as 500000, 500k or 2M (got {text!r})"
        )
    number, suffix = match.groups()
    # Decimal, not float, so "1.1M" is exactly 1100000 and never 1099999.99...
    value = Decimal(number) * _SCALE[suffix.lower()]
    if value != value.to_integral_value():
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of states")
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text!r}")
    return int(value)


#: Seconds between progress lines for a long --check walk; read at each call so
#: a test can shorten it. The first line waits this long too, so a walk that
#: finishes quickly prints nothing.
_PROGRESS_SECONDS = 2.0


class _ProgressLine:
    """Shows a long ``--check`` walk moving: an ASCII line on ``stream`` every
    :data:`_PROGRESS_SECONDS`, fed by the walk's ``on_progress`` callback.

    Only wired up when stderr is a terminal, so piped or captured output never
    carries it; the report itself still goes to stdout as before.
    """

    def __init__(
        self, stream: TextIO, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._stream = stream
        self._clock = clock
        self._start = self._last = clock()

    def __call__(self, progress: WalkProgress) -> None:
        now = self._clock()
        if now - self._last < _PROGRESS_SECONDS:
            return
        self._last = now
        print(
            f"nanorpg: checking... {progress.states} states found, "
            f"{progress.frontier} still to expand, depth {progress.depth} "
            f"({now - self._start:.0f}s)",
            file=self._stream,
            flush=True,
        )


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
        "--check-mode",
        choices=CHECK_MODES,
        metavar="MODE",
        help="prove the story 'whole' (walk every reachable state) or by "
        "'regions', overriding meta.json's \"check\" for this run",
    )
    parser.add_argument(
        "--region",
        action="append",
        metavar="ID",
        help="with --check, prove only this region (named by its entry scene) "
        "and show its arrival states and size; repeatable. Implies "
        "--check-mode regions.",
    )
    parser.add_argument(
        "--witness",
        action="append",
        type=Path,
        metavar="PATH",
        help="with --check on a regions story, a witness file (routes of choice "
        "indices from the start, or a --record recording) or a directory of "
        "them, replayed to confirm what they reach; repeatable. Without it, "
        "the story's own witnesses.json (or witnesses/) is used",
    )
    parser.add_argument(
        "--witness-out",
        type=Path,
        metavar="PATH",
        help="with --check, first search for routes to every scene and choice "
        "no witness confirms yet (a seeded, repeatable search through the real "
        "game), add them to the witness file at PATH (kept routes and all), "
        "then check with it",
    )
    parser.add_argument(
        "--against",
        type=Path,
        metavar="PATH",
        help="with --check on a regions story, compare each region's outcomes "
        "with the stub of the same id in the skeleton story at PATH: they must "
        "be equal",
    )
    parser.add_argument(
        "--max-states",
        type=_state_budget,
        default=DEFAULT_MAX_STATES,
        metavar="N",
        help="ceiling on states explored by --check before it stops and warns of "
        f"a possibly-incomplete walk (default: {DEFAULT_MAX_STATES}); k and M "
        "suffixes work, e.g. 500k or 5M. Raise it for a large story; cost grows "
        "roughly linearly, about 1.5 s and 100-200 MB per million states.",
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


def _write_witnesses(
    story: Story,
    out: Path,
    kept: dict[str, tuple[int, ...]],
    witnesses: list[tuple[str, tuple[int, ...]]],
) -> list[tuple[str, tuple[int, ...]]]:
    """Repair the routes in ``out``, search for routes no witness has, and
    write them all back; every witness now."""
    repaired = []
    for label, route in kept.items():
        if needs_repair(story, route, label):
            fixed = repair_route(story, route, label)
            if fixed is not None:
                kept[label] = tuple(fixed)
                repaired.append(label)
    # A route in ``out`` wins over another file's route of the same label.
    known = [(k, r) for k, r in witnesses if k not in kept] + list(kept.items())
    found = cover(story, witnesses=known)
    routes = {**kept, **found.routes}
    out.write_text(format_witnesses(routes), encoding="utf-8")
    if repaired:
        print(
            f"nanorpg: repaired {len(repaired)} witness route"
            f"{_plural(repaired)} in {out}: {', '.join(repaired)}."
        )
    missing = len(found.missing)
    still = (
        f"{missing} scene{_plural(found.missing)} or choices still unconfirmed "
        "(the check below says which)."
        if missing
        else "every scene and choice is confirmed."
    )
    print(
        f"nanorpg: wrote {len(found.routes)} new witness "
        f"route{_plural(found.routes)} to {out} ({len(routes)} in all); {still}"
    )
    return [*known, *found.routes.items()]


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

    if args.check_mode is not None:
        story = replace(story, check=args.check_mode)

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
        on_progress: _ProgressLine | None = None
        if sys.stderr.isatty():
            on_progress = _ProgressLine(sys.stderr)
        if args.region:
            story = replace(story, check="regions")
            declared = declared_regions(story)
            unknown = [r for r in args.region if r not in declared]
            if unknown:
                listed = ", ".join(declared) or "none"
                print(
                    f"nanorpg: no region is declared on {', '.join(unknown)} "
                    f"(regions: {listed})",
                    file=sys.stderr,
                )
                return 2
        sources = (
            args.witness if args.witness is not None else story_witnesses(story_path)
        )
        out = args.witness_out
        try:
            witnesses = [
                (w.label, w.route) for path in sources for w in read_witnesses(path)
            ]
            kept = (
                {w.label: w.route for w in read_witnesses(out)}
                if out is not None and out.exists()
                else {}
            )
        except WitnessError as err:
            print(f"nanorpg: cannot read witnesses:\n{err}", file=sys.stderr)
            return 2
        if out is not None:
            witnesses = _write_witnesses(story, out, kept, witnesses)
        skeleton = None
        if args.against is not None:
            try:
                skeleton = as_contract(
                    load_any(_resolve_story(args.against), sources=_SOURCES)
                )
                validate(skeleton)
            except ContentError as err:
                print(
                    f"nanorpg: cannot load the skeleton at {args.against}:\n{err}",
                    file=sys.stderr,
                )
                return 2
        report = analyze_story(
            story,
            max_states=args.max_states,
            on_progress=on_progress,
            regions=args.region,
            witnesses=witnesses,
            against=skeleton,
        )
        print(format_report(report))
        return 0 if report.ok else 1

    if args.validate:
        # The author lint reads the story alone, so --validate can afford it:
        # the deep, state-aware questions stay with --check and its walk.
        notes = lint_story(story)
        block = format_findings(notes)
        if block:
            print(block)
        if story.check == "regions":
            waiting = relying_on_regions(story, region_scenes(story))
            if waiting:
                print(
                    "nanorpg: region checks (run --check) must prove "
                    f"{len(waiting)} scene{_plural(waiting)} not total on their own."
                )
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
