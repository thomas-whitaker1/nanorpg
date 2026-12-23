"""Time, size and profile the ``--check`` walk on generated or real stories.

Run from the repo root, e.g.::

    python -m benchmarks.profile_walk                  # every preset, timed
    python -m benchmarks.profile_walk deep --cprofile  # where the time goes
    python -m benchmarks.profile_walk wide --tracemalloc  # bytes per state
    python -m benchmarks.profile_walk --reference      # the original walk
    python -m benchmarks.profile_walk custom --chapters 8 --sides 12

For each story it prints the states explored, the walk's and the checks' wall
time, seconds per 100k states, and (with ``--tracemalloc``) the tracemalloc peak per
state. ``--reference`` swaps in :mod:`.reference_walk`, the frozen original, so
before/after numbers come from one command on one machine.
"""

from __future__ import annotations

import argparse
import cProfile
import pstats
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path

from benchmarks.reference_walk import reference_walk_states
from benchmarks.storygen import Knobs, add_knob_arguments, generate, knobs_from
from nanorpg.engine.analysis import DEFAULT_CHECKS, WalkResult, walk_states
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import Story

Walker = Callable[..., WalkResult]

_ROOT = Path(__file__).resolve().parents[1]
_CONTENT = _ROOT / "src" / "nanorpg" / "content"

#: Generated shapes, each stressing a different part of the state.
PRESETS: dict[str, Knobs] = {
    # A small story whose state is dominated by a falling var and once keys.
    "deep": Knobs(chapters=2),
    # Mid-sized: many chapters, flags cleared at every seam, a memory per seam.
    "wide": Knobs(chapters=6, sides=10, falling=0, once=1, rising=1),
    # Flagship-sized (800+ scenes): once keys carried forever explode the space,
    # so this one always runs to the cap -- it measures the rate at scale.
    "flagship": Knobs(chapters=40, sides=18, falling=0, once=1, rising=1, memory=0),
}


def _real(name: str) -> Story:
    """A bundled story, or ``base-pack`` merged the way ``--with`` does."""
    base, _, pack = name.partition("-")
    story = load_story(_CONTENT / base)
    if pack:
        story = merge_stories(story, load_story(_ROOT / "expansions" / name))
    return story


def _measure(
    name: str, story: Story, walker: Walker, max_states: int, memory: bool
) -> None:
    if memory:
        tracemalloc.start()
    start = time.perf_counter()
    walk = walker(story, max_states=max_states)
    walked = time.perf_counter() - start
    peak = 0
    if memory:
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    start = time.perf_counter()
    findings = [f for check in DEFAULT_CHECKS for f in check.run(story, walk)]
    checked = time.perf_counter() - start
    states = walk.states_explored
    line = (
        f"{name:22} scenes={len(story.scenes):4} states={states:8}"
        f"{'+' if walk.truncated else ' '} walk={walked:7.2f}s "
        f"checks={checked:6.3f}s  s/100k={walked / states * 100_000:5.2f}"
        f"  findings={len(findings)}"
    )
    if memory:
        line += f"  bytes/state={peak / states:6.0f}"
    print(line, flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "stories",
        nargs="*",
        help=f"presets ({', '.join(PRESETS)}), 'custom' (the knob options), "
        "or a bundled story such as olympiad-rivals; default: every preset",
    )
    parser.add_argument("--max-states", type=int, default=2_000_000)
    parser.add_argument("--reference", action="store_true", help="the original walk")
    parser.add_argument("--tracemalloc", action="store_true", help="peak bytes")
    parser.add_argument("--cprofile", action="store_true", help="top hot spots")
    parser.add_argument("--top", type=int, default=25, help="cProfile rows")
    add_knob_arguments(parser)
    args = parser.parse_args(argv)
    walker: Walker = reference_walk_states if args.reference else walk_states

    for name in args.stories or list(PRESETS):
        if name == "custom":
            story = generate(knobs_from(args))
        elif name in PRESETS:
            story = generate(PRESETS[name])
        else:
            story = _real(name)
        if args.cprofile:
            profiler = cProfile.Profile()
            profiler.enable()
            _measure(name, story, walker, args.max_states, memory=False)
            profiler.disable()
            stats = pstats.Stats(profiler).strip_dirs().sort_stats("tottime")
            stats.print_stats(args.top)
        else:
            _measure(name, story, walker, args.max_states, args.tracemalloc)


if __name__ == "__main__":
    main()
