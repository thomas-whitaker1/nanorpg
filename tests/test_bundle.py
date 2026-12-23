"""Single-file story bundles: round-trip fidelity, parsing, and file I/O."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanorpg.engine.bundle import (
    BUNDLE_VERSION,
    bundle_story,
    is_bundle_path,
    parse_bundle,
    read_bundle,
    write_bundle,
)
from nanorpg.engine.loader import bundled_demo_path, load_story
from nanorpg.engine.models import (
    AddonSpec,
    Choice,
    Condition,
    ContentError,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)


def feature_rich_story() -> Story:
    """A story whose choices touch every serializable field, both set and unset."""
    scene_a = Scene(
        "a",
        "The crossroads.",
        (
            # all_flags set; every other condition field empty.
            Choice("flagged", "b", condition=Condition(all_flags=("seen",))),
            # any/none/items/vars set (two ops on one var); all_flags empty.
            Choice(
                "gated",
                "b",
                condition=Condition(
                    any_flags=("a1", "a2"),
                    none_flags=("dead",),
                    items=("key",),
                    var_checks=(VarCheck("v", "gte", 1), VarCheck("v", "lt", 9)),
                ),
            ),
            # effect: flags + vars, no item moves.
            Choice(
                "bless",
                "b",
                effect=Effect(
                    set_flags=(("blessed", True), ("cursed", False)),
                    var_ops=(VarOp("favor", "inc", 1), VarOp("gold", "set", 0)),
                ),
            ),
            # effect: item moves only, no flags or vars.
            Choice(
                "trade",
                "b",
                effect=Effect(add_items=("sword",), remove_items=("key",)),
            ),
            # once + locked + a plain self-goto (no effect/condition).
            Choice("retry", "a", once=True, locked="The way back is barred."),
            # empty condition and empty effect round-trip as `{}`, not None.
            Choice("noop", "b", condition=Condition(), effect=Effect()),
        ),
    )
    scene_b = Scene("b", "The end of the road.", (), art="signpost")
    return Story(
        title="Crossroads",
        start="a",
        scenes={"a": scene_a, "b": scene_b},
        art={"signpost": "  +--+\n  |  |"},
        # A bare-name addon and a configured one: both serialization forms.
        addons=(AddonSpec("undo"), AddonSpec("status", {"vars": ["v"], "items": True})),
    )


def test_round_trip_through_a_dict_is_exact() -> None:
    story = feature_rich_story()
    assert parse_bundle(bundle_story(story)) == story


def test_round_trip_preserves_the_bundled_demo() -> None:
    story = load_story(bundled_demo_path())
    assert parse_bundle(bundle_story(story)) == story


def test_write_then_read_round_trips_a_file(tmp_path: Path) -> None:
    story = feature_rich_story()
    path = tmp_path / "tale.nanostory"
    write_bundle(story, path)
    assert read_bundle(path) == story


def test_bundle_records_its_version() -> None:
    assert bundle_story(feature_rich_story())["nanorpg_story"] == BUNDLE_VERSION


def test_is_bundle_path_keys_off_the_suffix() -> None:
    assert is_bundle_path(Path("tale.nanostory"))
    assert not is_bundle_path(Path("tale.json"))
    assert not is_bundle_path(Path("a_directory"))


def test_every_bad_scene_in_a_bundle_is_reported_at_once() -> None:
    data = {
        "nanorpg_story": BUNDLE_VERSION,
        "title": "T",
        "start": "a",
        "scenes": {"a": {"text": 5}, "b": {"text": "B"}, "c": {}},
    }
    with pytest.raises(ContentError) as excinfo:
        parse_bundle(data)
    assert str(excinfo.value).startswith("story content has 2 problems:")
    assert [p.scene for p in excinfo.value.problems] == ["a", "c"]


def _valid_bundle() -> dict[str, object]:
    return {
        "nanorpg_story": BUNDLE_VERSION,
        "title": "T",
        "start": "a",
        "scenes": {"a": {"text": "Hello."}},
        "art": {},
    }


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: ["not a dict"], "story bundle must be an object"),
        (lambda d: {**d, "nanorpg_story": 99}, "unsupported story bundle version"),
        (lambda d: {**d, "nanorpg_story": True}, "unsupported story bundle version"),
        (lambda d: {**d, "nanorpg_story": 1.0}, "unsupported story bundle version"),
        (lambda d: {**d, "bogus": [1, 2]}, r"story bundle has unknown field\(s\)"),
        (
            lambda d: {k: v for k, v in d.items() if k != "title"},
            "'title' must be a string",
        ),
        (lambda d: {**d, "start": 5}, "'start' must be a string"),
        (lambda d: {**d, "scenes": []}, "'scenes' must be an object"),
        (lambda d: {**d, "scenes": {"a": {"text": 5}}}, "must be a string"),
        (lambda d: {**d, "art": []}, "'art' must be an object"),
        (lambda d: {**d, "art": {"pic": 5}}, "art 'pic' must be a string"),
        (lambda d: {**d, "addons": "undo"}, "'addons' must be a list"),
        # A shared bundle is the untrusted-content path: nothing in it may carry
        # an escape sequence to the terminal, whichever field hides it.
        (
            lambda d: {**d, "title": "T\033[2J"},
            "'title' contains a control character",
        ),
        (
            lambda d: {**d, "scenes": {"a": {"text": "Boo!\033[2J"}}},
            "'text' contains a control character",
        ),
        (
            lambda d: {**d, "scenes": {"a\033[2J": {"text": "Hi."}}},
            "scene id contains a control character",
        ),
        (
            lambda d: {**d, "art": {"pic": "|_|\033[2J"}},
            "art 'pic' contains a control character",
        ),
        (
            lambda d: {**d, "art": {"pic\033[2J": "|_|"}},
            "story bundle art id contains a control character",
        ),
    ],
)
def test_parse_bundle_rejects_malformed_envelopes(mutate: object, message: str) -> None:
    with pytest.raises(ContentError, match=message):
        parse_bundle(mutate(_valid_bundle()))  # type: ignore[operator]


def test_read_bundle_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="story bundle not found"):
        read_bundle(tmp_path / "absent.nanostory")


def test_read_bundle_reports_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "broken.nanostory"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ContentError, match="invalid JSON"):
        read_bundle(path)


def test_read_bundle_reports_a_duplicate_key(tmp_path: Path) -> None:
    # A bundle keys scenes by id, so a repeated one would silently drop a scene.
    path = tmp_path / "twice.nanostory"
    path.write_text(
        '{"nanorpg_story": 1, "title": "T", "start": "a", '
        '"scenes": {"a": {"text": "A"}, "a": {"text": "B"}}}',
        encoding="utf-8",
    )
    with pytest.raises(ContentError, match=r"twice\.nanostory: duplicate key 'a'"):
        read_bundle(path)


def test_read_bundle_reports_deeply_nested_json(tmp_path: Path) -> None:
    # json.loads raises RecursionError, not JSONDecodeError, past a certain depth.
    path = tmp_path / "deep.nanostory"
    path.write_text("[" * 20_000 + "]" * 20_000, encoding="utf-8")
    with pytest.raises(ContentError, match="invalid JSON"):
        read_bundle(path)


def test_read_bundle_reports_non_utf8_bytes(tmp_path: Path) -> None:
    # UnicodeDecodeError is a ValueError, not an OSError: its own except arm.
    path = tmp_path / "raw.nanostory"
    path.write_bytes(b'{"nanorpg_story": 1, "title": "\xff\xfe"}')
    with pytest.raises(ContentError, match="could not read story bundle"):
        read_bundle(path)


def test_read_bundle_reports_an_unreadable_path(tmp_path: Path) -> None:
    # A directory is not FileNotFound; reading it raises a different OSError.
    with pytest.raises(ContentError, match="could not read story bundle"):
        read_bundle(tmp_path)


def test_write_bundle_reports_a_bad_destination(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="could not write story bundle"):
        write_bundle(feature_rich_story(), tmp_path / "no_such_dir" / "x.nanostory")


def test_written_bundle_is_human_readable_json(tmp_path: Path) -> None:
    path = tmp_path / "tale.nanostory"
    write_bundle(feature_rich_story(), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["title"] == "Crossroads"
    assert path.read_text(encoding="utf-8").endswith("\n")
