"""CLI entry point: argument handling, error reporting, and launching play."""

from __future__ import annotations

import importlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from nanorpg.cli import _state_budget, main


def _write_min_story(root: Path) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "A door.",
                    "choices": [{"label": "Leave", "goto": "out"}],
                },
                "out": {"text": "Outside. The end."},
            }
        ),
        encoding="utf-8",
    )
    (root / "meta.json").write_text(
        json.dumps({"title": "Tiny", "start": "start"}), encoding="utf-8"
    )
    return root


def test_missing_story_reports_and_exits_nonzero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["--story", "definitely-not-a-real-path-xyz"])
    assert code == 2
    assert "cannot load story" in capsys.readouterr().err


def test_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert "nanorpg" in capsys.readouterr().out


def test_plays_a_story_and_quits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--story", str(_write_min_story(tmp_path)), "--no-color"])
    assert code == 0
    assert "Tiny" in capsys.readouterr().out


def test_declared_status_addon_renders_during_play(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A pure content directory enables a configured HUD via meta.json alone.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps({"start": {"text": "Hi.", "choices": []}}), encoding="utf-8"
    )
    (tmp_path / "meta.json").write_text(
        json.dumps(
            {
                "title": "Hud",
                "start": "start",
                "addons": [{"name": "status", "vars": ["vigor"]}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--story", str(tmp_path), "--no-color"])
    assert code == 0
    assert "vigor 0" in capsys.readouterr().out


def test_unknown_addon_in_meta_reports_and_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    story = _write_min_story(tmp_path)
    (story / "meta.json").write_text(
        json.dumps({"title": "Tiny", "start": "start", "addons": ["teleport"]}),
        encoding="utf-8",
    )
    code = main(["--story", str(story)])
    assert code == 2
    assert "unknown addon 'teleport'" in capsys.readouterr().err


def test_broken_story_reports_validation_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {"start": {"text": "x", "choices": [{"label": "go", "goto": "ghost"}]}}
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Broken", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path)])
    assert code == 2
    assert "ghost" in capsys.readouterr().err


def test_export_writes_a_bundle_then_exits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    out = tmp_path / "tiny.nanostory"
    code = main(["--story", str(src), "--export", str(out)])
    assert code == 0
    assert out.is_file()
    assert "exported" in capsys.readouterr().out


def test_export_requires_a_story(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--export", "out.nanostory"])
    assert code == 2
    assert "--export requires --story" in capsys.readouterr().err


def test_export_of_a_broken_story_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {"start": {"text": "x", "choices": [{"label": "go", "goto": "ghost"}]}}
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Broken", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--export", str(tmp_path / "x.nanostory")])
    assert code == 2  # validation fails before anything is written
    assert not (tmp_path / "x.nanostory").exists()


def test_export_to_a_bad_destination_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    # A valid story, but the destination directory does not exist.
    dest = tmp_path / "gone" / "x.nanostory"
    code = main(["--story", str(src), "--export", str(dest)])
    assert code == 2
    assert "could not export story" in capsys.readouterr().err


def test_graph_writes_dot_then_exits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    out = tmp_path / "tiny.dot"
    code = main(["--story", str(src), "--graph", str(out)])
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert "digraph story {" in text
    assert '"start" -> "out" [label="Leave"];' in text
    assert "wrote a dot graph" in capsys.readouterr().out


def test_graph_honors_the_format_and_label_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    out = tmp_path / "tiny.mmd"
    code = main(
        [
            "--story",
            str(src),
            "--graph",
            str(out),
            "--graph-format",
            "mermaid",
            "--graph-labels",
            "text",
        ]
    )
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert "flowchart LR" in text
    assert '["start: A door."]' in text
    assert "wrote a mermaid graph" in capsys.readouterr().out


def test_graph_covers_expansions_layered_with_with(tmp_path: Path) -> None:
    base = _write_min_story(tmp_path / "base")
    ext = _write_expansion(tmp_path / "ext")
    out = tmp_path / "merged.dot"
    code = main(["--story", str(base), "--with", str(ext), "--graph", str(out)])
    assert code == 0
    # The graph is of the merged story: the pack's grafted edge and new scene.
    text = out.read_text(encoding="utf-8")
    assert '"start" -> "cellar" [label="Cellar"];' in text
    assert '"cellar" [label="cellar", shape=doubleoctagon];' in text


def test_graph_requires_a_story(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--graph", "out.dot"])
    assert code == 2
    assert "--graph requires --story" in capsys.readouterr().err


def test_graph_to_a_bad_destination_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    dest = tmp_path / "gone" / "x.dot"
    code = main(["--story", str(src), "--graph", str(dest)])
    assert code == 2
    assert "could not write graph" in capsys.readouterr().err


def _write_two_step_story(root: Path) -> Path:
    """A story needing two choices to reach its ending (and declaring undo)."""
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "A door.",
                    "choices": [{"label": "Open it", "goto": "hall"}],
                },
                "hall": {
                    "text": "A hall.",
                    "choices": [{"label": "Walk on", "goto": "out"}],
                },
                "out": {"text": "Outside. The end."},
            }
        ),
        encoding="utf-8",
    )
    (root / "meta.json").write_text(
        json.dumps({"title": "Two", "start": "start", "addons": ["undo"]}),
        encoding="utf-8",
    )
    return root


def test_record_writes_a_path_that_replay_walks_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_two_step_story(tmp_path / "src")
    out = tmp_path / "run.nanopath"
    monkeypatch.setattr("builtins.input", _scripted_input(["1", "1"]))
    assert main(["--story", str(src), "--no-color", "--record", str(out)]) == 0
    assert "recorded 2 steps" in capsys.readouterr().out

    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["ending"] == "out"
    assert written["steps"][0] == {"scene": "start", "choice": 0, "label": "Open it"}

    assert main(["--story", str(src), "--no-color", "--replay", str(out)]) == 0
    assert "replay matched the recording" in capsys.readouterr().out


def test_record_counts_a_single_step_in_the_singular(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    monkeypatch.setattr("builtins.input", _scripted_input(["1"]))
    code = main(
        ["--story", str(src), "--no-color", "--record", str(tmp_path / "one.nanopath")]
    )
    assert code == 0
    assert "recorded 1 step to" in capsys.readouterr().out


def test_record_warns_when_play_rewound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_two_step_story(tmp_path / "src")
    # Open the door, undo back to the start, then open it again: the recorded
    # steps no longer form one straight path, and the file says so.
    monkeypatch.setattr("builtins.input", _scripted_input(["1", "back", "1", "1"]))
    code = main(
        ["--story", str(src), "--no-color", "--record", str(tmp_path / "r.nanopath")]
    )
    assert code == 0
    assert "play rewound at step 2" in capsys.readouterr().err


def test_record_to_a_bad_destination_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    monkeypatch.setattr("builtins.input", _scripted_input([]))
    dest = tmp_path / "gone" / "r.nanopath"
    code = main(["--story", str(src), "--no-color", "--record", str(dest)])
    assert code == 2
    assert "could not write recording" in capsys.readouterr().err


def test_replay_reports_divergence_and_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    rec = tmp_path / "stale.nanopath"
    rec.write_text(
        json.dumps(
            {
                "version": 1,
                "start": "start",
                "ending": "out",
                "steps": [{"scene": "cellar", "choice": 0, "label": "Cellar"}],
            }
        ),
        encoding="utf-8",
    )
    code = main(["--story", str(src), "--no-color", "--replay", str(rec)])
    assert code == 1
    err = capsys.readouterr().err
    assert "replay diverged" in err
    assert "step 1 ('Cellar')" in err


def test_replay_of_an_unreadable_recording_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    code = main(["--story", str(src), "--replay", str(tmp_path / "absent.nanopath")])
    assert code == 2
    assert "cannot replay" in capsys.readouterr().err


def test_replay_requires_a_story(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--replay", "run.nanopath"])
    assert code == 2
    assert "--replay requires --story" in capsys.readouterr().err


def test_record_and_replay_cannot_be_combined(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["--story", "demo", "--record", "a.nanopath", "--replay", "b.nanopath"])
    assert code == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_new_scaffolds_a_story_then_exits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "mytale"
    code = main(["--new", str(target)])
    assert code == 0
    out = capsys.readouterr().out
    assert "created a new story" in out
    # The point of the flag is the next step, so it has to name it.
    assert f"--story {target}" in out
    # What it wrote is playable straight away: --validate agrees, no menu, no edits.
    assert main(["--story", str(target), "--validate"]) == 0


def test_new_refuses_an_occupied_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "occupied"
    target.mkdir()
    (target / "notes.txt").write_text("mine", encoding="utf-8")
    code = main(["--new", str(target)])
    assert code == 2
    assert "non-empty directory" in capsys.readouterr().err
    assert list(target.iterdir()) == [target / "notes.txt"]


def test_plays_a_story_from_a_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    src = _write_min_story(tmp_path / "src")
    bundle = tmp_path / "tiny.nanostory"
    main(["--story", str(src), "--export", str(bundle)])
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--story", str(bundle), "--no-color"])
    assert code == 0
    assert "Tiny" in capsys.readouterr().out


def _write_expansion(root: Path) -> Path:
    """An expansion that grafts a 'Cellar' choice onto the base 'start' scene."""
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "ext.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "",
                    "choices": [{"label": "Cellar", "goto": "cellar"}],
                },
                "cellar": {"text": "A dark cellar. The end."},
            }
        ),
        encoding="utf-8",
    )
    (root / "meta.json").write_text(
        json.dumps({"title": "Cellar Pack", "start": "start"}), encoding="utf-8"
    )
    return root


def test_with_layers_an_expansion_into_play(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _write_min_story(tmp_path / "base")
    ext = _write_expansion(tmp_path / "ext")
    # Pick the grafted choice (index 2: Leave, then the appended Cellar), then quit.
    monkeypatch.setattr("builtins.input", _scripted_input(["2", "quit"]))
    code = main(["--story", str(base), "--with", str(ext), "--no-color"])
    assert code == 0
    assert "A dark cellar." in capsys.readouterr().out


def test_with_accepts_a_bundle_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _write_min_story(tmp_path / "base")
    ext = _write_expansion(tmp_path / "ext")
    bundle = tmp_path / "cellar.nanostory"
    main(["--story", str(ext), "--export", str(bundle)])
    monkeypatch.setattr("builtins.input", _scripted_input(["2", "quit"]))
    code = main(["--story", str(base), "--with", str(bundle), "--no-color"])
    assert code == 0
    assert "A dark cellar." in capsys.readouterr().out


def test_with_requires_a_story(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--with", "ext"])
    assert code == 2
    assert "--with requires --story" in capsys.readouterr().err


def test_with_reports_a_broken_overlay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _write_min_story(tmp_path / "base")
    code = main(["--story", str(base), "--with", "definitely-not-real-xyz"])
    assert code == 2
    assert "cannot load story" in capsys.readouterr().err


def test_module_entrypoint_runs() -> None:
    # `python -m nanorpg` must work as an alternative to the console script.
    result = subprocess.run(
        [sys.executable, "-m", "nanorpg", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "nanorpg" in result.stdout


def test_dunder_main_executes_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    # Run nanorpg/__main__.py with __name__ == "__main__" for coverage of the shim.
    monkeypatch.setattr(sys, "argv", ["nanorpg", "--version"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("nanorpg.__main__", run_name="__main__")
    assert excinfo.value.code == 0


def test_dunder_main_import_does_not_launch() -> None:
    # The other half of the shim's guard: imported under its own name (not
    # "__main__"), it must expose `main` without running it -- importing the
    # package's entry point should never start a game.
    module = importlib.import_module("nanorpg.__main__")
    assert module.main is main


def test_unreachable_scene_emits_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "Start.",
                    "choices": [{"label": "stay", "goto": "start"}],
                },
                "orphan": {"text": "Nobody comes here."},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Lonely", "start": "start"}), encoding="utf-8"
    )
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--story", str(tmp_path), "--no-color"])
    assert code == 0
    assert "unreachable scene 'orphan'" in capsys.readouterr().err


def test_validate_reports_valid_and_exits_zero_without_playing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # No input is fed: --validate must not start the play loop.
    def _no_input(_prompt: str = "") -> str:
        raise AssertionError("play loop should not run under --validate")

    monkeypatch.setattr("builtins.input", _no_input)
    code = main(["--story", str(_write_min_story(tmp_path)), "--validate"])
    assert code == 0
    assert "is valid (0 warnings, 0 lint notes)" in capsys.readouterr().out


def test_validate_singular_warning_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "Start.",
                    "choices": [{"label": "stay", "goto": "start"}],
                },
                "orphan": {"text": "Nobody comes here."},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Lonely", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--validate"])
    assert code == 0
    out = capsys.readouterr()
    assert "is valid (1 warning, 0 lint notes)" in out.out
    assert "unreachable scene 'orphan'" in out.err


def test_validate_runs_the_author_lint_without_walking(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 'seen' is set and never read: a lint finding, not a validator warning, so
    # --validate only reports it because it now runs the static checks too.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "Start.",
                    "choices": [
                        {
                            "label": "go",
                            "goto": "end",
                            "effect": {"flags": {"seen": True}},
                        }
                    ],
                },
                "end": {"text": "Done."},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Inert", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--validate"])
    # The story is sound -- a lint note is advice, so it must not fail the run.
    assert code == 0
    out = capsys.readouterr().out
    assert "warning: flag 'seen' is set by an effect" in out
    assert "is valid (0 warnings, 1 lint note)" in out
    # The walk facts belong to --check; a run that never walked must not claim them.
    assert "states explored" not in out


def test_validate_broken_story_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {"start": {"text": "x", "choices": [{"label": "go", "goto": "ghost"}]}}
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Broken", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--validate"])
    assert code == 2
    assert "ghost" in capsys.readouterr().err


def test_check_reports_clean_story_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # --check must analyze and exit without starting the play loop.
    def _no_input(_prompt: str = "") -> str:
        raise AssertionError("play loop should not run under --check")

    monkeypatch.setattr("builtins.input", _no_input)
    code = main(["--story", str(_write_min_story(tmp_path)), "--check"])
    assert code == 0
    assert "no structural problems found." in capsys.readouterr().out


def test_check_max_states_caps_the_walk(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # --max-states bounds --check's walk; a tiny cap forces the truncation warning
    # even on a finite story, proving the flag reaches the analyzer.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "start": {
                    "text": "x",
                    "choices": [
                        {
                            "label": "climb",
                            "goto": "start",
                            "if": {"vars": {"n": {"lt": 9}}},
                            "effect": {"vars": {"n": {"inc": 1}}},
                        },
                        {"label": "stop", "goto": "done"},
                    ],
                },
                "done": {"text": "the end."},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Counter", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--check", "--max-states", "3"])
    assert code == 0
    assert "may be incomplete" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("0", "must be at least 1, got '0'"),
        ("0k", "must be at least 1, got '0k'"),
        ("many", "expected a number of states such as 500000, 500k or 2M"),
        ("5G", "(got '5G')"),
        ("-3", "(got '-3')"),
        ("1.5", "'1.5' is not a whole number of states"),
        ("1.2345k", "'1.2345k' is not a whole number of states"),
    ],
)
def test_max_states_must_be_a_positive_int(
    value: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--check", "--max-states", value])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "states"),
    [
        ("3", 3),
        ("500k", 500_000),
        ("500K", 500_000),
        ("2M", 2_000_000),
        ("2m", 2_000_000),
        ("1.5M", 1_500_000),
        ("1.1m", 1_100_000),
        (" 7k ", 7_000),
    ],
)
def test_max_states_accepts_k_and_m_suffixes(text: str, states: int) -> None:
    assert _state_budget(text) == states


def test_check_unfinishable_story_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A story that only loops has no ending: a structural error, exit code 1.
    (tmp_path / "scenes").mkdir()
    (tmp_path / "scenes" / "s.json").write_text(
        json.dumps(
            {"start": {"text": "x", "choices": [{"label": "stay", "goto": "start"}]}}
        ),
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps({"title": "Endless", "start": "start"}), encoding="utf-8"
    )
    code = main(["--story", str(tmp_path), "--check"])
    assert code == 1
    assert "reaches an ending" in capsys.readouterr().out


def _scripted_input(lines: list[str]) -> object:
    """A `builtins.input` replacement that returns successive lines, then EOF."""
    pending = iter(lines)

    def read(_prompt: str = "") -> str:
        try:
            return next(pending)
        except StopIteration as err:
            raise EOFError from err

    return read


def test_list_reports_bundled_stories(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--list"])
    assert code == 0
    out = capsys.readouterr().out
    assert "demo" in out
    assert "A Light in the Hollow" in out
    assert "olympiad" in out


def test_list_with_no_stories_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [])
    code = main(["--list"])
    assert code == 2
    assert "no bundled stories" in capsys.readouterr().err


def test_story_name_resolves_to_bundled(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--story", "olympiad", "--no-color"])
    assert code == 0
    assert "The Olive Crown" in capsys.readouterr().out


def test_menu_selection_launches_chosen_story(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    one = _write_min_story(tmp_path / "one")
    two = _write_min_story(tmp_path / "two")
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [one, two])
    # Bad input (out of range) re-prompts, then pick story 2, then quit it.
    monkeypatch.setattr("builtins.input", _scripted_input(["9", "2", "quit"]))
    code = main(["--no-color"])
    assert code == 0
    out = capsys.readouterr().out
    assert "Choose a story" in out
    assert "Enter a number from 1 to 2" in out  # the re-prompt notice
    assert "Tiny" in out  # the chosen story actually ran


def test_menu_reprompts_on_digit_like_input_that_int_rejects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    one = _write_min_story(tmp_path / "one")
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [one])
    # Both tokens pass str.isdigit() but once raised ValueError out of the menu.
    monkeypatch.setattr(
        "builtins.input", _scripted_input(["\u00b2", "9" * 5000, "1", "quit"])
    )
    code = main(["--no-color"])
    assert code == 0
    out = capsys.readouterr().out
    assert "Enter a number from 1 to 1" in out  # the re-prompt notice
    assert "A door." in out  # the story still started afterwards


def test_menu_quit_exits_without_playing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    one = _write_min_story(tmp_path / "one")
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [one])
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    code = main(["--no-color"])
    assert code == 0
    # The menu lists titles; "A door." only appears once the story actually runs.
    assert "A door." not in capsys.readouterr().out


def test_menu_eof_quits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = _write_min_story(tmp_path / "one")
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [one])
    monkeypatch.setattr("builtins.input", _scripted_input([]))
    assert main(["--no-color"]) == 0


def test_no_story_and_none_bundled_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: [])
    code = main(["--no-color"])
    assert code == 2
    assert "no bundled stories" in capsys.readouterr().err


def test_keyboard_interrupt_during_play_exits_130(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _InterruptingGame:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def run(self) -> None:
            raise KeyboardInterrupt

    monkeypatch.setattr("nanorpg.cli.Game", _InterruptingGame)
    code = main(["--story", str(_write_min_story(tmp_path)), "--no-color"])
    assert code == 130
