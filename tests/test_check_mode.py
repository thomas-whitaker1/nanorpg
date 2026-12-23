"""meta.json "check": how --check proves a story, whole or by regions."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from nanorpg.cli import main
from nanorpg.engine.analysis import (
    DEFAULT_CHECKS,
    analyze_story,
    format_report,
)
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import ContentError, Scene, Story, parse_check
from nanorpg_mcp import tools

_SCENES: dict[str, Any] = {
    "a": {
        "text": "t",
        "choices": [
            {"label": "go", "goto": "end", "effect": {"flags": {"spare": True}}}
        ],
    },
    "end": {"text": "The end."},
}


def _write(root: Path, scenes: dict[str, Any] = _SCENES, **meta: Any) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": "T", "start": "a", **meta}), encoding="utf-8"
    )
    return root


def _story(check: str = "whole") -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in _SCENES.items()}
    return Story("T", "a", scenes, {}, check=check)


def test_the_mode_parses() -> None:
    assert parse_check("whole") == "whole"
    assert parse_check("regions") == "regions"
    with pytest.raises(ContentError, match='must be "whole" or "regions"'):
        parse_check("parts")
    with pytest.raises(ContentError, match="'check' must be a string"):
        parse_check(1)


def test_the_loader_reads_the_mode(tmp_path: Path) -> None:
    assert load_story(_write(tmp_path / "w")).check == "whole"
    assert load_story(_write(tmp_path / "r", check="regions")).check == "regions"
    with pytest.raises(ContentError, match=r"meta.json 'check' must be"):
        load_story(_write(tmp_path / "x", check="all"))


def test_the_base_owns_the_mode() -> None:
    assert merge_stories(_story("whole"), _story("regions")).check == "whole"
    assert merge_stories(_story("regions"), _story("whole")).check == "regions"


def test_the_mode_round_trips_through_a_bundle() -> None:
    assert "check" not in bundle_story(_story())
    bundle = bundle_story(_story("regions"))
    assert bundle["check"] == "regions"
    assert parse_bundle(bundle) == _story("regions")
    with pytest.raises(ContentError, match="story bundle 'check' must be"):
        parse_bundle({**bundle, "check": "half"})


def test_a_regions_report_runs_the_static_checks_by_name() -> None:
    report = analyze_story(_story("regions"))
    assert report.mode == "regions"
    assert [f.code for f in report.findings] == ["write-only-flag"]
    walk_only = [c for c in DEFAULT_CHECKS if c.name == "softlock"]
    assert analyze_story(_story("regions"), checks=walk_only).findings == ()
    assert analyze_story(_story()).mode == "whole"


def test_a_regions_report_says_what_it_did_not_prove() -> None:
    text = format_report(analyze_story(_story("regions")))
    assert text.splitlines()[0].startswith("mode: regions  |")
    assert "reachability: 2/2 scenes and 1/1 choices confirmed" in text
    assert "warning: flag 'spare'" in text
    clean = replace(_story("regions"), scenes={"a": Scene("a", "t")})
    assert format_report(analyze_story(clean)).endswith("no structural problems found.")


def test_check_mode_overrides_the_declared_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    whole = _write(tmp_path / "w")
    regions = _write(tmp_path / "r", check="regions")
    assert main(["--story", str(regions), "--check"]) == 0
    assert capsys.readouterr().out.startswith("mode: regions")
    assert main(["--story", str(regions), "--check", "--check-mode", "whole"]) == 0
    assert capsys.readouterr().out.startswith("reachable scenes: 2")
    assert main(["--story", str(whole), "--check", "--check-mode", "regions"]) == 0
    assert capsys.readouterr().out.startswith("mode: regions")
    # No region, so no scene waits on one.
    assert main(["--story", str(regions), "--validate"]) == 0
    assert "region checks" not in capsys.readouterr().out


def test_whole_mode_output_is_unchanged_by_the_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    story = _write(tmp_path / "w")
    main(["--story", str(story), "--check"])
    plain = capsys.readouterr().out
    main(["--story", str(story), "--check", "--check-mode", "whole"])
    assert capsys.readouterr().out == plain
    assert plain == (
        "reachable scenes: 2  |  endings reached: 1  |  states explored: 2\n"
        "endings: end\n"
        "  warning: flag 'spare' is set by an effect but no condition ever "
        "reads it and no addon displays it -- setting it changes nothing\n"
    )


def test_an_unknown_check_mode_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--check-mode", "parts"])
    assert "invalid choice" in capsys.readouterr().err


def test_set_story_info_sets_and_clears_the_mode(tmp_path: Path) -> None:
    path = str(_write(tmp_path))
    result = tools.set_story_info(path, check="regions")
    assert result["ok"] is True
    assert result["changed"] == ["check"]
    assert load_story(Path(path)).check == "regions"
    full = tools.check_story(path, depth="full")
    assert full["ok"] is True
    cleared = tools.set_story_info(path, check="whole")
    assert "check" not in cleared["now_set"]
