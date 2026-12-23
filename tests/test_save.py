"""Save/load serialization: round-trip and rejection of bad save files."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanorpg.engine.save import SAVE_VERSION, SaveError, load_game, save_game
from nanorpg.engine.state import GameState


def test_round_trip_preserves_state(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    state = GameState(
        scene="cellar",
        flags={"met_witch", "gate_open"},
        inventory=["lantern", "key"],
        vars={"gold": 7, "score": -2},
        consumed={"clearing#0"},
    )
    save_game(state, path)
    restored = load_game(path)
    assert restored.state == state


def test_save_records_title_and_timestamp(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    save_game(GameState(scene="a"), path, title="My Story")
    restored = load_game(path)
    assert restored.title == "My Story"
    assert restored.saved_at and "UTC" in restored.saved_at


def test_title_defaults_to_none_when_omitted(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    save_game(GameState(scene="a"), path)  # no title given
    assert load_game(path).title is None


def test_title_must_be_a_string(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "title": 5}}', encoding="utf-8"
    )
    with pytest.raises(SaveError, match="'title' must be a string"):
        load_game(path)


def test_save_is_versioned_and_deterministic(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    save_game(GameState(scene="a", flags={"b", "a"}, consumed={"y", "x"}), path)
    text = path.read_text(encoding="utf-8")
    assert f'"version": {SAVE_VERSION}' in text
    # Sets are stored sorted, so the file is stable across runs.
    assert text.index('"a"') < text.index('"b"')
    assert text.index('"x"') < text.index('"y"')


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(SaveError, match="no save file"):
        load_game(tmp_path / "absent.nanosave")


def test_corrupt_json_raises(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(SaveError, match="not valid JSON"):
        load_game(path)


def test_duplicate_key_raises(tmp_path: Path) -> None:
    # Written as raw text: a Python dict cannot express a repeated key, and
    # json.loads would keep only the last one without the parser's hook.
    path = tmp_path / "slot.nanosave"
    path.write_text(
        '{"version": 2, "scene": "a", "scene": "b"}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="save file: duplicate key 'scene'"):
        load_game(path)


def test_wrong_version_raises(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text('{"version": 999, "scene": "a"}', encoding="utf-8")
    with pytest.raises(SaveError, match="unsupported save version"):
        load_game(path)


@pytest.mark.parametrize("version", ["true", f"{SAVE_VERSION}.0"])
def test_version_must_be_the_exact_int(tmp_path: Path, version: str) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(f'{{"version": {version}, "scene": "a"}}', encoding="utf-8")
    with pytest.raises(SaveError, match="unsupported save version"):
        load_game(path)


def test_unknown_field_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "gold": 5}}', encoding="utf-8"
    )
    with pytest.raises(SaveError, match=r"save file has unknown field\(s\): 'gold'"):
        load_game(path)


def test_duplicate_inventory_items_collapse_on_load(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "inventory": ["k", "lamp", "k"]}}',
        encoding="utf-8",
    )
    assert load_game(path).state.inventory == ["k", "lamp"]


def test_bad_field_type_raises(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "inventory": "lantern"}}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="'inventory' must be a list of strings"):
        load_game(path)


def test_missing_optional_fields_default_to_empty(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(f'{{"version": {SAVE_VERSION}, "scene": "a"}}', encoding="utf-8")
    restored = load_game(path)
    assert restored.state == GameState(scene="a")
    assert restored.title is None and restored.saved_at is None


def test_scene_must_be_a_string(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(f'{{"version": {SAVE_VERSION}, "scene": 5}}', encoding="utf-8")
    with pytest.raises(SaveError, match="'scene' must be a string"):
        load_game(path)


def test_var_must_be_a_number(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "vars": {{"gold": "lots"}}}}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="must be a number"):
        load_game(path)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "9" * 400])
def test_var_must_be_finite(tmp_path: Path, token: str) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "vars": {{"gold": {token}}}}}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="must be a finite number"):
        load_game(path)


def test_an_overflowed_var_is_refused_on_save(tmp_path: Path) -> None:
    # Play can still overflow a var to infinity; the save would be unreadable.
    state = GameState(scene="a", vars={"gold": float("inf")})
    path = tmp_path / "slot.nanosave"
    with pytest.raises(SaveError, match="overflowed"):
        save_game(state, path)
    assert not path.exists()


def test_vars_must_be_an_object(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "vars": [1, 2]}}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="'vars' must be an object"):
        load_game(path)


def test_var_name_must_be_printable(tmp_path: Path) -> None:
    # A save file is shared as freely as a story, and a var name is both quoted
    # back in errors and drawn by the status addon.
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "vars": {{"go\\u001bld": 1}}}}',
        encoding="utf-8",
    )
    with pytest.raises(SaveError, match="save var name contains a control character"):
        load_game(path)


def test_save_metadata_must_be_printable(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text(
        f'{{"version": {SAVE_VERSION}, "scene": "a", "saved_at": "\\u001b[2J"}}',
        encoding="utf-8",
    )
    with pytest.raises(
        SaveError, match=r"save field 'saved_at' contains a control character"
    ):
        load_game(path)


def test_non_object_save_raises(tmp_path: Path) -> None:
    path = tmp_path / "slot.nanosave"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(SaveError, match="save file must be an object"):
        load_game(path)


def test_write_to_unwritable_path_raises(tmp_path: Path) -> None:
    # Parent directory does not exist -> OSError -> SaveError.
    target = tmp_path / "no_such_dir" / "slot.nanosave"
    with pytest.raises(SaveError, match="could not write"):
        save_game(GameState(scene="a"), target)


def test_reading_a_non_utf8_save_raises(tmp_path: Path) -> None:
    # UnicodeDecodeError is a ValueError, not an OSError: its own except arm.
    path = tmp_path / "slot.nanosave"
    path.write_bytes(b'{"version": 2, "scene": "\xff\xfe"}')
    with pytest.raises(SaveError, match="could not read"):
        load_game(path)


def test_reading_a_deeply_nested_save_raises(tmp_path: Path) -> None:
    # json.loads raises RecursionError, not JSONDecodeError, past a certain depth.
    path = tmp_path / "slot.nanosave"
    path.write_text("[" * 20_000 + "]" * 20_000, encoding="utf-8")
    with pytest.raises(SaveError, match="not valid JSON"):
        load_game(path)


def test_reading_a_directory_raises(tmp_path: Path) -> None:
    # A directory is not a missing file: hits the non-FileNotFound OSError path.
    directory = tmp_path / "a_directory"
    directory.mkdir()
    with pytest.raises(SaveError, match="could not read"):
        load_game(directory)
