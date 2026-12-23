"""meta.json "order": where the launcher lists a story."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from nanorpg.cli import main
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import discover_stories, load_story, merge_stories
from nanorpg.engine.models import ContentError, Scene, Story, parse_order
from nanorpg_mcp import tools

_SCENES: dict[str, Any] = {"a": {"text": "The end."}}


def _write(root: Path, title: str = "T", **meta: Any) -> Path:
    (root / "scenes").mkdir(parents=True)
    (root / "scenes" / "s.json").write_text(json.dumps(_SCENES), encoding="utf-8")
    (root / "meta.json").write_text(
        json.dumps({"title": title, "start": "a", **meta}), encoding="utf-8"
    )
    return root


def _story(order: int | None = None) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in _SCENES.items()}
    return Story("T", "a", scenes, {}, order=order)


def test_the_order_parses() -> None:
    assert parse_order(1) == 1
    assert parse_order(40) == 40


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (0, "whole number from 1 up"),
        (-3, "whole number from 1 up"),
        (1.0, "whole number from 1 up"),
        (True, "must be a number"),
        ("1", "must be a number"),
        (None, "must be a number"),
        (2**60, "too large"),
    ],
)
def test_a_bad_order_is_refused(raw: Any, match: str) -> None:
    with pytest.raises(ContentError, match=match):
        parse_order(raw)


def test_the_loader_reads_the_order(tmp_path: Path) -> None:
    assert load_story(_write(tmp_path / "none")).order is None
    assert load_story(_write(tmp_path / "two", order=2)).order == 2
    with pytest.raises(ContentError, match=r"meta.json 'order' must be a number"):
        load_story(_write(tmp_path / "null", order=None))


def test_the_base_owns_the_order() -> None:
    assert merge_stories(_story(), _story(1)).order is None
    assert merge_stories(_story(3), _story(1)).order == 3


def test_the_order_round_trips_through_a_bundle() -> None:
    assert "order" not in bundle_story(_story())
    assert parse_bundle(bundle_story(_story())) == _story()
    bundle = bundle_story(_story(2))
    assert bundle["order"] == 2
    assert parse_bundle(bundle) == _story(2)
    with pytest.raises(ContentError, match="story bundle 'order' must be"):
        parse_bundle({**bundle, "order": 0})


def test_discovery_lists_ordered_stories_first(tmp_path: Path) -> None:
    _write(tmp_path / "alpha")
    _write(tmp_path / "beta", order=2)
    _write(tmp_path / "gamma", order=1)
    _write(tmp_path / "delta", order=2)
    _write(tmp_path / "aardvark")
    broken = tmp_path / "zero"
    broken.mkdir()
    (broken / "meta.json").write_text("{ not json", encoding="utf-8")
    names = [path.name for path in discover_stories(tmp_path)]
    # Lowest order first, ties by name; then the unordered (a broken meta.json
    # included) by name.
    assert names == ["gamma", "beta", "delta", "aardvark", "alpha", "zero"]


def test_the_launcher_and_list_follow_the_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write(tmp_path / "apple", title="Apple")
    _write(tmp_path / "zebra", title="Zebra", order=1)
    found = discover_stories(tmp_path)
    monkeypatch.setattr("nanorpg.cli.discover_stories", lambda *a, **k: found)
    assert main(["--list"]) == 0
    out = capsys.readouterr().out
    assert out.index("zebra") < out.index("apple")
    monkeypatch.setattr("builtins.input", lambda _prompt="": "quit")
    assert main(["--no-color"]) == 0
    menu = capsys.readouterr().out
    assert "1) Zebra" in menu
    assert "2) Apple" in menu


def test_set_story_info_sets_and_clears_the_order(tmp_path: Path) -> None:
    path = str(_write(tmp_path))
    result = tools.set_story_info(path, order=3)
    assert result["ok"] is True
    assert result["changed"] == ["order"]
    assert load_story(Path(path)).order == 3
    cleared = tools.set_story_info(path, order=0)
    assert cleared["ok"] is True
    assert "order" not in cleared["now_set"]
    assert load_story(Path(path)).order is None


def test_set_story_info_refuses_a_bad_order_before_writing(tmp_path: Path) -> None:
    root = _write(tmp_path)
    before = (root / "meta.json").read_text(encoding="utf-8")
    answer = tools.set_story_info(str(root), order=-1)
    assert answer["ok"] is False
    assert "whole number from 1 up" in answer["problems"][0]["message"]
    assert (root / "meta.json").read_text(encoding="utf-8") == before
