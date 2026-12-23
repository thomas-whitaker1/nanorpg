"""Recording a played path and replaying it: the file format and both readers."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from nanorpg.engine.extensions import default_addons
from nanorpg.engine.game import Game
from nanorpg.engine.models import Choice, Condition, Effect, Scene, Story
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.replay import (
    RECORD_VERSION,
    Recorder,
    Recording,
    Replayer,
    ReplayError,
    Step,
    parse_recording,
    read_recording,
    recording_data,
    write_recording,
)


def make_story() -> Story:
    """A story where an authored index and its displayed position diverge.

    In ``gate``, choice 1 is gated on the key and choice 0 is one-time, so the
    positions on offer shift as the key is taken -- which is exactly the drift a
    recording of bare typed numbers would silently follow.
    """
    scenes = {
        "gate": Scene(
            "gate",
            "A locked gate.",
            (
                Choice(
                    "Take the key",
                    "gate",
                    effect=Effect(add_items=("key",)),
                    once=True,
                ),
                Choice(
                    "Unlock the door",
                    "hall",
                    condition=Condition(items=("key",)),
                ),
                Choice("Walk away", "away"),
            ),
        ),
        "hall": Scene("hall", "A cold hall.", (Choice("Rest", "end"),)),
        "away": Scene("away", "You leave the gate behind."),
        "end": Scene("end", "You rest at last."),
    }
    return Story(title="Gate", start="gate", scenes=scenes, art={})


def scripted_reader(inputs: Iterable[str]) -> Callable[[str], str]:
    """A read function feeding ``inputs``, then 'quit' forever (safety net)."""
    iterator = iter(inputs)

    def read(_prompt: str) -> str:
        return next(iterator, "quit")

    return read


def make_game(*, addons: bool = False) -> Game:
    """A quiet game over :func:`make_story`, ready for a reader to be attached."""
    return Game(
        make_story(),
        renderer=Renderer(io.StringIO(), color=False, clear=False),
        addons=default_addons() if addons else None,
    )


def record(inputs: Iterable[str], *, addons: bool = False) -> Recorder:
    """Play ``inputs`` through a recorded game and return the recorder."""
    game = make_game(addons=addons)
    recorder = Recorder(game, scripted_reader(inputs))
    game.read_line = recorder
    game.run()
    return recorder


def replay(recording: Recording) -> tuple[Replayer, Game]:
    """Drive a fresh game from ``recording`` and return the replayer and game."""
    game = make_game()
    replayer = Replayer(game, recording)
    game.read_line = replayer
    game.run()
    return replayer, game


# --------------------------------------------------------------------------- #
# The file format
# --------------------------------------------------------------------------- #


def test_write_and_read_round_trip(tmp_path: Path) -> None:
    recording = Recording(
        start="gate",
        ending="end",
        steps=(Step("gate", 0, "Take the key"), Step("hall", 0, "Rest")),
        title="Gate",
        recorded_at="2026-08-05 12:00 UTC",
    )
    path = tmp_path / "path.nanopath"
    write_recording(recording, path)
    assert read_recording(path) == recording


def test_metadata_and_labels_are_optional() -> None:
    recording = parse_recording(
        {
            "version": RECORD_VERSION,
            "start": "gate",
            "ending": "away",
            "steps": [{"scene": "gate", "choice": 2}],
        }
    )
    assert recording.title is None
    assert recording.recorded_at is None
    assert recording.steps[0].label == ""


def test_absent_steps_read_as_an_empty_path() -> None:
    recording = parse_recording(
        {"version": RECORD_VERSION, "start": "gate", "ending": "gate"}
    )
    assert recording.steps == ()


def test_wrong_version_is_refused() -> None:
    with pytest.raises(ReplayError, match="unsupported recording version"):
        parse_recording({"version": 99, "start": "gate", "ending": "end"})


@pytest.mark.parametrize("version", [True, float(RECORD_VERSION), str(RECORD_VERSION)])
def test_version_must_be_the_exact_int(version: object) -> None:
    # `true == 1` and `1.0 == 1`; a version tag is a contract, not a number.
    with pytest.raises(ReplayError, match="unsupported recording version"):
        parse_recording({"version": version, "start": "gate", "ending": "end"})


def test_recording_must_be_an_object() -> None:
    with pytest.raises(ReplayError, match="recording must be an object"):
        parse_recording([1, 2, 3])


def test_steps_must_be_a_list() -> None:
    with pytest.raises(ReplayError, match="recording 'steps' must be a list"):
        parse_recording(
            {"version": RECORD_VERSION, "start": "g", "ending": "e", "steps": {}}
        )


def test_unknown_envelope_field_is_refused() -> None:
    with pytest.raises(ReplayError, match="'fingerprint'"):
        parse_recording(
            {
                "version": RECORD_VERSION,
                "start": "gate",
                "ending": "end",
                "fingerprint": "abc",
            }
        )


def test_unknown_step_field_is_refused() -> None:
    with pytest.raises(ReplayError, match="recording step 1"):
        parse_recording(
            {
                "version": RECORD_VERSION,
                "start": "gate",
                "ending": "end",
                "steps": [{"scene": "gate", "choice": 0, "postion": 1}],
            }
        )


def test_choice_must_be_a_whole_non_negative_index() -> None:
    for bad in (1.5, -1):
        with pytest.raises(ReplayError, match="whole number from 0 up"):
            parse_recording(
                {
                    "version": RECORD_VERSION,
                    "start": "gate",
                    "ending": "end",
                    "steps": [{"scene": "gate", "choice": bad}],
                }
            )


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_non_finite_choice_is_refused_not_a_traceback(bad: float) -> None:
    with pytest.raises(ReplayError, match="finite number"):
        parse_recording(
            {
                "version": RECORD_VERSION,
                "start": "gate",
                "ending": "end",
                "steps": [{"scene": "gate", "choice": bad}],
            }
        )


def test_non_ascii_label_is_refused() -> None:
    with pytest.raises(ReplayError, match="non-ASCII character"):
        parse_recording(
            {
                "version": RECORD_VERSION,
                "start": "gate",
                "ending": "end",
                "steps": [{"scene": "gate", "choice": 0, "label": "café"}],
            }
        )


def test_duplicate_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "dupe.nanopath"
    path.write_text(
        '{"version": 1, "start": "a", "start": "b", "ending": "a"}', encoding="utf-8"
    )
    with pytest.raises(ReplayError, match="duplicate key 'start'"):
        read_recording(path)


def test_invalid_json_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "broken.nanopath"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ReplayError, match="not valid JSON"):
        read_recording(path)


def test_undecodable_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "binary.nanopath"
    path.write_bytes(b"\xff\xfe\x00\x00")
    with pytest.raises(ReplayError, match="could not read"):
        read_recording(path)


def test_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ReplayError, match="no recording at"):
        read_recording(tmp_path / "absent.nanopath")


def test_unwritable_path_is_refused(tmp_path: Path) -> None:
    recording = Recording(start="gate", ending="gate")
    with pytest.raises(ReplayError, match="could not write recording"):
        write_recording(recording, tmp_path / "no-such-dir" / "p.nanopath")


def test_serialized_shape_is_the_documented_one() -> None:
    data = recording_data(Recording(start="gate", ending="end", steps=(Step("g", 3),)))
    assert data["version"] == RECORD_VERSION
    assert data["steps"] == [{"scene": "g", "choice": 3, "label": ""}]


# --------------------------------------------------------------------------- #
# Recording a session
# --------------------------------------------------------------------------- #


def test_records_authored_indices_not_typed_positions() -> None:
    # "1" twice: the first takes the key (index 0), and once it is consumed the
    # gated door becomes the first thing on offer -- index 1 at position 1.
    recorder = record(["1", "1", "1"])
    recording = recorder.recording()
    assert recording.steps == (
        Step("gate", 0, "Take the key"),
        Step("gate", 1, "Unlock the door"),
        Step("hall", 0, "Rest"),
    )
    assert recording.start == "gate"
    assert recording.ending == "end"
    assert recording.title == "Gate"
    assert recorder.broken_at is None


def test_commands_and_misfires_are_not_recorded() -> None:
    recorder = record(["help", "9", "banana", "2"])
    assert recorder.recording().steps == (Step("gate", 2, "Walk away"),)


def test_rewinding_play_is_reported_not_guessed() -> None:
    # Walk away to the ending, undo back to the gate, then take the key: the
    # trail no longer runs straight from `start`, and step 2 is where it broke.
    recorder = record(["2", "back", "1"], addons=True)
    assert recorder.broken_at == 2
    assert len(recorder.recording().steps) == 2


# --------------------------------------------------------------------------- #
# Replaying one
# --------------------------------------------------------------------------- #


def test_replay_walks_the_recorded_path_to_its_ending() -> None:
    recording = record(["1", "1", "1"]).recording()
    replayer, game = replay(recording)
    assert replayer.outcome() is None
    assert game.state.scene == "end"


def test_replay_reports_a_scene_it_did_not_reach() -> None:
    recording = Recording(start="gate", ending="end", steps=(Step("hall", 0, "Rest"),))
    replayer, _game = replay(recording)
    problem = replayer.outcome()
    assert problem is not None
    assert "step 1 ('Rest')" in problem
    assert "recording is in scene 'hall'" in problem
    assert "play is in scene 'gate'" in problem


def test_replay_reports_a_choice_no_longer_on_offer() -> None:
    # Choice 1 is gated on the key, which this path never picks up.
    recording = Recording(
        start="gate", ending="hall", steps=(Step("gate", 1, "Unlock the door"),)
    )
    replayer, _game = replay(recording)
    problem = replayer.outcome()
    assert problem is not None
    assert "choice 1 of scene 'gate' is not available" in problem


def test_replay_reports_an_unlabelled_step_without_a_quote() -> None:
    recording = Recording(start="gate", ending="end", steps=(Step("hall", 0),))
    replayer, _game = replay(recording)
    problem = replayer.outcome()
    assert problem is not None
    assert problem.startswith("step 1: ")


def test_replay_reports_arriving_somewhere_else() -> None:
    # Every step replays cleanly, but the path lands in 'away', not 'end'.
    recording = Recording(
        start="gate", ending="end", steps=(Step("gate", 2, "Walk away"),)
    )
    replayer, game = replay(recording)
    problem = replayer.outcome()
    assert problem is not None
    assert "recording ends in scene 'end'" in problem
    assert "play ended in scene 'away'" in problem
    assert game.state.scene == "away"


def test_replay_refuses_a_recording_of_a_different_start() -> None:
    # The step would line up by accident; the start mismatch is the result.
    recording = Recording(
        start="elsewhere", ending="away", steps=(Step("gate", 2, "Walk away"),)
    )
    replayer, game = replay(recording)
    assert replayer.outcome() == (
        "the recording starts in scene 'elsewhere', "
        "but the story starts in scene 'gate'"
    )
    assert game.state.scene == "gate"  # nothing was walked


def test_replay_stops_at_the_first_divergence() -> None:
    # The second step is impossible; the third must never be attempted.
    recording = Recording(
        start="gate",
        ending="end",
        steps=(Step("gate", 0), Step("away", 0), Step("hall", 0)),
    )
    replayer, _game = replay(recording)
    problem = replayer.outcome()
    assert problem is not None
    assert problem.startswith("step 2")


def test_an_empty_recording_replays_to_the_start(tmp_path: Path) -> None:
    path = tmp_path / "empty.nanopath"
    path.write_text(
        json.dumps({"version": RECORD_VERSION, "start": "gate", "ending": "gate"}),
        encoding="utf-8",
    )
    replayer, game = replay(read_recording(path))
    assert replayer.outcome() is None
    assert game.state.scene == "gate"
