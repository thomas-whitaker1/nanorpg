"""The `--new` scaffold: what it writes is a sound, playable story.

The template is a literal in `engine/scaffold.py`, so nothing about it is
checked by reading it. These tests load what it writes and put it through the
same bill of health `test_shipped_content.py` demands of the stories that ship
-- validates clean, `--check`s clean, reaches an ending -- which is what makes
it safe to hand an author as their starting point.

The rest is the file-writing contract: an occupied target is refused, and a
write that fails partway leaves nothing behind.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from nanorpg.engine.analysis import analyze_story, format_report
from nanorpg.engine.game import Game
from nanorpg.engine.loader import load_story
from nanorpg.engine.models import ContentError, Story
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.scaffold import write_scaffold
from nanorpg.engine.validator import validate


def _scaffolded(root: Path) -> Story:
    write_scaffold(root)
    return load_story(root)


def test_scaffold_writes_the_documented_layout(tmp_path: Path) -> None:
    target = tmp_path / "mytale"
    write_scaffold(target)

    assert (target / "meta.json").is_file()
    assert (target / "scenes" / "story.json").is_file()
    # art/ is written empty: it marks where a <id>.txt goes without inventing
    # a picture the author then has to delete.
    assert (target / "art").is_dir()
    assert list((target / "art").iterdir()) == []

    meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
    assert meta["start"] in json.loads(
        (target / "scenes" / "story.json").read_text(encoding="utf-8")
    )


def test_scaffolded_story_is_sound(tmp_path: Path) -> None:
    story = _scaffolded(tmp_path / "mytale")

    assert validate(story) == []
    report = analyze_story(story)
    assert not report.truncated, format_report(report)
    # Not merely `ok`: a scaffold that greets its author with a warning teaches
    # the wrong thing, so the lint has to be silent too.
    assert report.findings == (), format_report(report)
    assert report.endings


def test_scaffolded_story_plays_to_an_ending(tmp_path: Path) -> None:
    story = _scaffolded(tmp_path / "mytale")
    # Take the lantern, then go down to the cellar -- the gated path, so this
    # also proves the generated condition and effect line up with each other.
    feed = iter(["1", "1"])
    game = Game(
        story,
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        read_line=lambda _prompt: next(feed, "quit"),
    )
    game.run()

    assert "lantern" in game.state.inventory
    assert game.state.scene == "cellar"
    assert story.scenes["cellar"].choices == ()


def test_scaffold_accepts_an_existing_empty_directory(tmp_path: Path) -> None:
    target = tmp_path / "empty"
    target.mkdir()
    write_scaffold(target)
    assert (target / "meta.json").is_file()


def test_scaffold_refuses_a_non_empty_directory(tmp_path: Path) -> None:
    target = tmp_path / "occupied"
    target.mkdir()
    (target / "notes.txt").write_text("mine", encoding="utf-8")

    with pytest.raises(ContentError, match="non-empty directory"):
        write_scaffold(target)

    assert list(target.iterdir()) == [target / "notes.txt"]


def test_scaffold_keeps_art_drawn_before_the_story(tmp_path: Path) -> None:
    # Art drawn first is no reason to
    # refuse: the story is written around it.
    target = tmp_path / "drawn"
    (target / "art").mkdir(parents=True)
    (target / "art" / "gate.txt").write_text("[]", encoding="utf-8")
    write_scaffold(target)
    assert (target / "meta.json").is_file()
    assert (target / "art" / "gate.txt").read_text(encoding="utf-8") == "[]"


def test_scaffold_refuses_a_file_named_art(tmp_path: Path) -> None:
    target = tmp_path / "odd"
    target.mkdir()
    (target / "art").write_text("not a folder", encoding="utf-8")
    with pytest.raises(ContentError, match="only an art/ folder"):
        write_scaffold(target)


def test_scaffold_refuses_an_existing_file(tmp_path: Path) -> None:
    target = tmp_path / "already.txt"
    target.write_text("mine", encoding="utf-8")

    with pytest.raises(ContentError, match="over a file"):
        write_scaffold(target)

    assert target.read_text(encoding="utf-8") == "mine"


def test_scaffold_reports_an_unwritable_path(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    with pytest.raises(ContentError, match="could not create a new story"):
        write_scaffold(blocker / "mytale")


def test_scaffold_on_a_missing_drive_fails_instead_of_recursing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On Windows a missing drive's root is its own parent and is not a
    # directory; with nothing reading as a directory, every platform walks up
    # to such a root.
    monkeypatch.setattr(Path, "is_dir", lambda self: False)
    with pytest.raises(ContentError, match="does not exist"):
        write_scaffold(tmp_path / "mytale")


def test_scaffold_reports_a_path_no_filesystem_accepts(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="could not create a new story"):
        write_scaffold(tmp_path / "bad\x00name")


def test_scaffold_leaves_nothing_behind_when_a_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "nested" / "mytale"
    real_write_text = Path.write_text
    written: list[Path] = []

    def failing_write_text(self: Path, data: str, **kwargs: object) -> int:
        written.append(self)
        if len(written) > 1:
            raise OSError("disk full")
        return real_write_text(self, data, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing_write_text)

    with pytest.raises(ContentError, match="could not create a new story"):
        write_scaffold(target)

    # Both the files written before the failure and every directory made for
    # them are gone -- including the parents brought into being on the way down.
    assert not target.exists()
    assert not (tmp_path / "nested").exists()
