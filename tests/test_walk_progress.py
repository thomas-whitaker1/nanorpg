"""How a long walk shows itself moving, and what a truncated one says next.

The walk reports progress through a callback and never prints; the CLI turns
that into a stderr line only on a terminal. A truncation finding quotes the
frontier's growth per depth so an author can tell "raise the budget" apart
from "this will never finish".
"""

from __future__ import annotations

import io
import json
from itertools import pairwise
from pathlib import Path

import pytest

from benchmarks.storygen import Knobs, generate
from nanorpg import cli
from nanorpg.engine.analysis import (
    DEFAULT_CHECKS,
    WalkProgress,
    WalkResult,
    analyze_story,
    walk_states,
)
from nanorpg.engine.models import (
    Choice,
    Condition,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)


def _tree() -> Story:
    """A start with two branches, one of which forks again, then an end."""
    scenes = {
        "a": Scene("a", "A", (Choice("left", "b"), Choice("right", "c"))),
        "b": Scene("b", "B", (Choice("on", "end"),)),
        "c": Scene("c", "C", (Choice("x", "d"), Choice("y", "e"))),
        "d": Scene("d", "D", (Choice("on", "end"),)),
        "e": Scene("e", "E", (Choice("on", "end"),)),
        "end": Scene("end", "The end."),
    }
    return Story("Tree", "a", scenes, {})


def _counter() -> Story:
    """One scene counting up and down forever, with a way out once low enough.

    Both directions on purpose: a var that only ever falls (or rises) is
    saturated past its thresholds, and the walk would finish.
    """
    up = Choice("up", "a", effect=Effect(var_ops=(VarOp("n", "inc", 1),)))
    down = Choice("down", "a", effect=Effect(var_ops=(VarOp("n", "inc", -1),)))
    out = Choice(
        "out", "end", condition=Condition(var_checks=(VarCheck("n", "lte", -3),))
    )
    scenes = {"a": Scene("a", "A", (up, down, out)), "end": Scene("end", "E")}
    return Story("Counter", "a", scenes, {})


def test_depth_sizes_count_the_states_first_found_at_each_depth() -> None:
    # Depth 0: a. Depth 1: b, c. Depth 2: end (from b), d, e. Depth 3: none new.
    walk = walk_states(_tree())
    assert walk.depth_sizes == (1, 2, 3)
    assert sum(walk.depth_sizes) == walk.states_explored


def test_a_complete_walk_accounts_for_every_state() -> None:
    walk = walk_states(generate(Knobs(chapters=1)))
    assert not walk.truncated
    assert sum(walk.depth_sizes) == walk.states_explored


@pytest.mark.parametrize("cap", [1, 2, 3, 4, 5, 6])
def test_a_truncated_walk_reports_only_complete_depths(cap: int) -> None:
    walk = walk_states(_tree(), max_states=cap)
    full = (1, 2, 3)
    assert walk.depth_sizes == full[: len(walk.depth_sizes)]
    assert sum(walk.depth_sizes) <= walk.states_explored


def test_progress_arrives_every_n_states_expanded() -> None:
    seen: list[WalkProgress] = []
    walk = walk_states(
        generate(Knobs(chapters=1)), on_progress=seen.append, progress_every=500
    )
    assert len(seen) == (walk.states_explored - 1) // 500
    for before, after in pairwise(seen):
        assert after.states >= before.states
        assert after.depth >= before.depth
    for snap in seen:
        assert 0 < snap.frontier <= snap.states <= walk.states_explored
        assert snap.depth < len(walk.depth_sizes)


def test_no_progress_without_a_callback_or_before_the_first_interval() -> None:
    seen: list[WalkProgress] = []
    walk_states(_tree(), on_progress=seen.append, progress_every=1_000)
    assert seen == []


def test_progress_every_must_be_positive() -> None:
    with pytest.raises(ValueError, match="progress_every must be at least 1"):
        walk_states(_tree(), progress_every=0)


def test_analyze_story_passes_progress_through() -> None:
    seen: list[WalkProgress] = []
    analyze_story(_counter(), max_states=200_000, on_progress=seen.append)
    assert seen  # 200k states expanded crosses the default interval


def _truncation_message(walk: WalkResult) -> str:
    (check,) = [c for c in DEFAULT_CHECKS if c.name == "truncation"]
    (finding,) = check.run(_tree(), walk)
    return finding.message


def _walk(depth_sizes: tuple[int, ...]) -> WalkResult:
    return WalkResult(
        frozenset(), frozenset(), frozenset(), 999, True, depth_sizes=depth_sizes
    )


def test_truncation_quotes_a_growing_frontier() -> None:
    message = _truncation_message(_walk((1, 2, 4, 8, 16, 32, 64)))
    assert message.startswith("analysis stopped after exploring 999 states")
    assert "may be incomplete" in message
    assert "new states at each of the last 6 depths: 2, 4, 8, 16, 32, 64" in message
    assert "still growing, so a larger budget may never finish" in message


def test_truncation_quotes_a_shrinking_frontier() -> None:
    message = _truncation_message(_walk((1, 40, 30)))
    assert "the last 3 depths: 1, 40, 30 -- shrinking" in message
    assert "a larger state budget will likely let it finish" in message


def test_truncation_judges_an_alternating_frontier_by_its_peaks() -> None:
    # Hub, spokes, hub...: depths alternate big and small. The last depth is
    # smaller than the one before, yet the peaks are climbing -- still growing.
    message = _truncation_message(_walk((1, 9, 2, 30, 4, 50, 6, 70, 8)))
    assert "the last 6 depths: 30, 4, 50, 6, 70, 8 -- still growing" in message


def test_truncation_sees_an_alternating_frontier_dying_down() -> None:
    message = _truncation_message(_walk((1, 90, 2, 70, 4, 50, 6, 30, 8)))
    assert "-- shrinking" in message


@pytest.mark.parametrize("sizes", [(), (1,)])
def test_truncation_without_a_trend_keeps_the_old_hint(
    sizes: tuple[int, ...],
) -> None:
    message = _truncation_message(_walk(sizes))
    assert message.endswith(
        "results may be incomplete (a var counting up inside a loop?)"
    )


def test_a_real_unbounded_counter_is_called_still_growing() -> None:
    report = analyze_story(_counter(), max_states=50)
    assert report.truncated
    assert any("still growing" in w for w in report.warnings)


# --------------------------------------------------------------------------- #
# The CLI's progress line
# --------------------------------------------------------------------------- #


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class _Clock:
    def __init__(self, *times: float) -> None:
        self._times = list(times)

    def __call__(self) -> float:
        return self._times.pop(0)


def test_progress_line_waits_for_its_interval() -> None:
    out = io.StringIO()
    line = cli._ProgressLine(out, clock=_Clock(0.0, 1.0, 2.5, 3.0, 5.0))
    for states in (100, 200, 300, 400):
        line(WalkProgress(states, states // 2, 7))
    # 1.0 is too soon; 2.5 prints; 3.0 is too soon after 2.5; 5.0 prints.
    assert out.getvalue().splitlines() == [
        "nanorpg: checking... 200 states found, 100 still to expand, depth 7 (2s)",
        "nanorpg: checking... 400 states found, 200 still to expand, depth 7 (5s)",
    ]


def _write_counter(root: Path) -> Path:
    (root / "scenes").mkdir()
    scenes = {
        "a": {
            "text": "x",
            "choices": [
                {"label": "up", "goto": "a", "effect": {"vars": {"n": {"inc": 1}}}},
                {"label": "down", "goto": "a", "effect": {"vars": {"n": {"inc": -1}}}},
                {"label": "out", "goto": "end", "if": {"vars": {"n": {"lte": -3}}}},
            ],
        },
        "end": {"text": "the end."},
    }
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "Counter", "start": "a"}), encoding="utf-8"
    )
    return root


def test_check_shows_progress_on_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    terminal = _Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    monkeypatch.setattr(cli, "_PROGRESS_SECONDS", 0.0)
    code = cli.main(
        ["--story", str(_write_counter(tmp_path)), "--check", "--max-states", "200k"]
    )
    assert code == 0
    lines = terminal.getvalue().splitlines()
    assert lines
    assert all(line.startswith("nanorpg: checking... ") for line in lines)
    assert "may be incomplete" in capsys.readouterr().out


def test_check_shows_no_progress_off_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_PROGRESS_SECONDS", 0.0)
    code = cli.main(
        ["--story", str(_write_counter(tmp_path)), "--check", "--max-states", "200k"]
    )
    assert code == 0
    assert "checking..." not in capsys.readouterr().err
