"""The repeated-prose lint: a passage copied into scenes one player reads.

Fixtures are inline and tiny; the sentence below is the one copied around.
Shipped content is held to zero findings by test_shipped_content.py.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nanorpg.engine.analysis import STATIC_CHECKS, lint_story
from nanorpg.engine.analysis.echoes import PROSE_WINDOW, repeated_prose
from nanorpg.engine.bundle import bundle_story, parse_bundle
from nanorpg.engine.loader import load_story, merge_stories
from nanorpg.engine.models import (
    Choice,
    Condition,
    ContentError,
    Paragraph,
    Scene,
    Story,
    parse_refrains,
)
from nanorpg_mcp import tools

#: Thirteen words: over the window, so any two scenes sharing it are compared.
LINE = "The old king sits by the fire and counts his dead sons again."


def _story(scenes: dict[str, Scene], refrains: tuple[str, ...] = ()) -> Story:
    return Story(title="T", start="a", scenes=scenes, art={}, refrains=refrains)


def _chain(*texts: str) -> dict[str, Scene]:
    """Scenes a -> b -> c ... in a line, one text each; the last is an ending."""
    ids = [chr(ord("a") + i) for i in range(len(texts))]
    return {
        sid: Scene(sid, text, (Choice("On.", ids[i + 1]),) if i + 1 < len(ids) else ())
        for i, (sid, text) in enumerate(zip(ids, texts, strict=True))
    }


def test_the_check_is_in_the_author_lint() -> None:
    assert "repeated-prose" in {check.name for check in STATIC_CHECKS}
    (finding,) = lint_story(_story(_chain(f"Dawn. {LINE}", f"Dusk. {LINE}")))
    assert finding.code == "repeated-prose"


def test_a_passage_two_scenes_on_one_route_share_is_reported() -> None:
    (finding,) = repeated_prose(_story(_chain(f"Dawn. {LINE}", f"Dusk. {LINE}")))
    assert finding.scene == "a"
    assert finding.message == (
        "scenes 'a' and 'b' repeat a passage of 13 words, and one playthrough can "
        'read both: "The old king sits by the fire and counts his dead sons..."'
    )


def test_case_and_punctuation_do_not_hide_a_copy() -> None:
    shouted = "THE OLD KING -- sits by the fire; and counts his dead sons, again!"
    assert len(repeated_prose(_story(_chain(LINE, shouted)))) == 1


def test_a_passage_shorter_than_the_window_is_not_reported() -> None:
    short = " ".join(LINE.split()[: PROSE_WINDOW - 1])
    assert repeated_prose(_story(_chain(short, short))) == []


def test_a_long_passage_is_quoted_short_and_counted_whole() -> None:
    long_line = f"{LINE} {LINE.replace('king', 'queen')}"
    (finding,) = repeated_prose(_story(_chain(long_line, long_line)))
    assert "repeat a passage of 26 words" in finding.message
    assert finding.message.endswith(
        '"The old king sits by the fire and counts his dead sons..."'
    )


def test_three_scenes_are_named_together() -> None:
    (finding,) = repeated_prose(_story(_chain(LINE, LINE, LINE)))
    assert finding.message.startswith(
        "scenes 'a', 'b' and 'c' repeat a passage of 13 words, and one playthrough "
        "can read more than one of them"
    )


def test_two_passages_are_two_findings() -> None:
    other = "A crow lands on the wall and looks at you as if it knew."
    findings = repeated_prose(
        _story(_chain(f"{LINE} Then. {other}", f"{other} Later. {LINE}"))
    )
    assert len(findings) == 2


def test_a_scene_repeating_itself_across_its_paragraphs_is_not_reported() -> None:
    held = Condition(all_flags=("x",))
    scene = Scene("a", LINE, paragraphs=(Paragraph(held, LINE),))
    assert repeated_prose(_story({"a": scene})) == []


def test_paragraphs_are_compared_like_text() -> None:
    held = Condition(all_flags=("x",))
    scenes = _chain("Dawn.", "Dusk.")
    scenes["b"] = Scene("b", "Dusk.", paragraphs=(Paragraph(held, LINE),))
    scenes["a"] = Scene("a", LINE, (Choice("On.", "b"),))
    assert len(repeated_prose(_story(scenes))) == 1


def test_endings_one_player_cannot_both_read_may_share_text() -> None:
    scenes = {
        "a": Scene("a", "Fork.", (Choice("Left.", "l"), Choice("Right.", "r"))),
        "l": Scene("l", "Left.", (Choice("On.", "end_l"),)),
        "r": Scene("r", "Right.", (Choice("On.", "end_r"),)),
        "end_l": Scene("end_l", f"You win. {LINE}"),
        "end_r": Scene("end_r", f"You lose. {LINE}"),
    }
    assert repeated_prose(_story(scenes)) == []


def test_the_alternatives_of_one_fork_may_share_their_opening() -> None:
    # A venue's variants: the hub offers one per state and comes back round.
    scenes = {
        "a": Scene("a", "Hub.", (Choice("Visit.", "v0"), Choice("Visit.", "v1"))),
        "v0": Scene("v0", f"{LINE} Cold.", (Choice("Back.", "a"),)),
        "v1": Scene("v1", f"{LINE} Warm.", (Choice("Back.", "a"),)),
    }
    assert repeated_prose(_story(scenes)) == []


def test_a_later_scene_reached_through_a_loop_is_reported() -> None:
    scenes = {
        "a": Scene("a", LINE, (Choice("On.", "b"),)),
        "b": Scene("b", "Middle.", (Choice("Again.", "a"), Choice("On.", "c"))),
        "c": Scene("c", "Years later.", (Choice("On.", "d"),)),
        "d": Scene("d", f"Even later. {LINE}"),
    }
    (finding,) = repeated_prose(_story(scenes))
    assert finding.message.startswith("scenes 'a' and 'd' repeat")


def test_a_reach_backwards_counts_too() -> None:
    # 'b' sorts first but is read second: the search runs both ways.
    scenes = {
        "a": Scene("a", "Start.", (Choice("On.", "z"),)),
        "z": Scene("z", LINE, (Choice("On.", "b"),)),
        "b": Scene("b", LINE),
    }
    (finding,) = repeated_prose(_story(scenes))
    assert finding.message.startswith("scenes 'b' and 'z' repeat")


def test_a_dangling_link_does_not_break_the_lint() -> None:
    scenes = _chain(LINE, LINE)
    scenes["a"] = Scene("a", LINE, (Choice("On.", "b"), Choice("Lost.", "nowhere")))
    assert len(repeated_prose(_story(scenes))) == 1


def test_a_refrain_is_left_out() -> None:
    story = _story(_chain(f"Dawn. {LINE}", f"Dusk. {LINE}"), refrains=(LINE,))
    assert repeated_prose(story) == []


def test_a_refrain_matches_however_it_is_punctuated() -> None:
    story = _story(_chain(LINE, LINE), refrains=("the OLD king sits by the fire, and",))
    assert repeated_prose(story) == []  # the rest is under the window


def test_words_beside_a_refrain_are_still_compared() -> None:
    tail = "and then he weeps for the one who lived, and for the land"
    story = _story(
        _chain(f"{LINE} {tail}", f"{LINE} {tail}"),
        refrains=(LINE, "--"),  # a refrain with no words matches nothing
    )
    (finding,) = repeated_prose(story)
    assert "a passage of 13 words" in finding.message
    assert '"and then he weeps' in finding.message


def test_a_lone_quote_mark_is_not_a_word() -> None:
    spaced = LINE.replace("fire", "fire ' ")
    assert len(repeated_prose(_story(_chain(LINE, spaced)))) == 1


def test_findings_come_in_a_stable_order() -> None:
    other = "A crow lands on the wall and looks at you as if it knew."
    scenes = _chain(other, LINE, other, LINE)
    first = [f.message for f in repeated_prose(_story(scenes))]
    assert first == [f.message for f in repeated_prose(_story(scenes))]
    assert first[0].startswith("scenes 'a' and 'c'")


# --------------------------------------------------------------------------- #
# refrains in meta.json, a bundle, an expansion and the MCP server
# --------------------------------------------------------------------------- #


def test_refrains_parse_from_a_list_of_strings() -> None:
    assert parse_refrains([LINE]) == (LINE,)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("a refrain", "must be a list of strings"),
        ([LINE, LINE], "more than once"),
        (["  "], "has an empty refrain"),
    ],
)
def test_bad_refrains_are_refused(raw: object, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        parse_refrains(raw)


def _write(root: Path, meta: Mapping[str, object]) -> Path:
    (root / "scenes").mkdir(parents=True)
    scenes = {
        "a": {"text": LINE, "choices": [{"label": "On.", "goto": "b"}]},
        "b": {"text": LINE},
    }
    (root / "scenes" / "s.json").write_text(json.dumps(scenes), encoding="utf-8")
    (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return root


def test_meta_json_carries_refrains(tmp_path: Path) -> None:
    root = _write(tmp_path, {"title": "T", "start": "a", "refrains": [LINE]})
    story = load_story(root)
    assert story.refrains == (LINE,)
    assert repeated_prose(story) == []


def test_a_bundle_keeps_refrains(tmp_path: Path) -> None:
    meta = {"title": "T", "start": "a", "refrains": [LINE]}
    bundle = bundle_story(load_story(_write(tmp_path, meta)))
    assert bundle["refrains"] == [LINE]
    assert parse_bundle(bundle).refrains == (LINE,)
    assert "refrains" not in bundle_story(_story(_chain("A.")))


def test_an_expansion_adds_refrains() -> None:
    base = _story(_chain("A."), refrains=("one refrain",))
    pack = _story({}, refrains=("one refrain", "another refrain"))
    assert merge_stories(base, pack).refrains == ("one refrain", "another refrain")


def test_set_story_info_sets_and_clears_refrains(tmp_path: Path) -> None:
    root = _write(tmp_path, {"title": "T", "start": "a"})
    result = tools.check_story(str(root))
    (repeat,) = [p for p in result["problems"] if p["code"] == "repeated-prose"]
    assert "set_story_info(refrains=" in repeat["fix"]
    answer = tools.set_story_info(str(root), refrains=[LINE])
    assert answer["ok"] is True
    assert answer["changed"] == ["refrains"]
    assert load_story(root).refrains == (LINE,)
    # The answer names each warning the refrain removed, so one that covers
    # more than was meant is noticed.
    assert answer["silenced"] == [repeat["message"]]
    assert "silenced" not in tools.set_story_info(str(root), refrains=[LINE])
    assert not [p for p in answer["problems"] if p["code"] == "repeated-prose"]
    cleared = tools.set_story_info(str(root), refrains=[])
    assert "refrains" not in cleared["now_set"]
    assert [p["code"] for p in cleared["problems"]] == ["repeated-prose"]


def test_refrains_on_a_story_that_does_not_parse_silence_nothing(
    tmp_path: Path,
) -> None:
    root = _write(tmp_path, {"title": "T", "start": "a"})
    (root / "scenes" / "bad.json").write_text("{", "utf-8")
    answer = tools.set_story_info(str(root), refrains=[LINE])
    assert answer["ok"] is True
    assert "silenced" not in answer


def test_set_story_info_refuses_a_bad_refrain_before_writing(tmp_path: Path) -> None:
    root = _write(tmp_path, {"title": "T", "start": "a"})
    answer = tools.set_story_info(str(root), refrains=[LINE, LINE])
    assert answer["ok"] is False
    assert "refrains" not in json.loads((root / "meta.json").read_text("utf-8"))


def test_every_scene_of_a_repeat_sees_it(tmp_path: Path) -> None:
    # 'b' sorts second, so the problem is located at 'a'; b's author must
    # still be shown it, in b's part and when writing b.
    root = _write(tmp_path, {"title": "T", "start": "a"})
    (finding,) = repeated_prose(load_story(root))
    assert (finding.scene, finding.scenes) == ("a", ("a", "b"))
    part = tools.check_story(str(root), prefix="b")
    (repeat,) = [p for p in part["problems"] if p["code"] == "repeated-prose"]
    assert repeat["scenes"] == ["a", "b"]
    written = tools.write_scene(str(root), "b", text=f"Later. {LINE}")
    assert [p["code"] for p in written["problems"]] == ["repeated-prose"]
