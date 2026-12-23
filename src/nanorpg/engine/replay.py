"""Record a played path through a story, and replay it back.

Driving a specific path today means piping choice numbers
(``printf '1\\n2\\nquit\\n' | nanorpg --story demo``). That works, but a typed
number is a *position among the choices currently available*, not a reference to
a choice: add a gate, flip a flag's meaning, or layer an expansion, and the same
script walks somewhere else without saying so.

A recording stores the pair the engine already treats as stable -- the scene id
and the choice's **authored index**, exactly the key ``once`` markers use
(``scene_id#index``), which append-only merging is designed to preserve. That
survives every edit expansions survive, and where it does *not* survive an edit,
the replay can say so: a recorded scene that is not the scene play is in, or a
recorded index no longer on offer, stops the replay and names the step.

Like :mod:`nanorpg.engine.bundle` and :mod:`nanorpg.engine.graph`, this is an
opt-in *plugin*: the CLI composes it behind ``--record``/``--replay`` and the
core loader and play loop never import it. :class:`~nanorpg.engine.game.Game`
already takes a ``read_line``, so a replay is simply a reader and a recorder is
a wrapper around one -- ``game.py`` needs no seam of its own.

The on-disk file is versioned JSON, like a save or a bundle. What it
deliberately does *not* hold is a per-step fingerprint of the player's state:
that would make every legitimate content edit diverge, which is the fragility
this module exists to remove, one level up.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.extensions import QUIT, build_registry
from nanorpg.engine.game import Game
from nanorpg.engine.input import parse_input
from nanorpg.engine.shapes import ShapeChecker
from nanorpg.engine.state import available_choices

__all__ = [
    "RECORD_SUFFIX",
    "RECORD_VERSION",
    "Recorder",
    "Recording",
    "ReplayError",
    "Replayer",
    "Step",
    "parse_recording",
    "read_recording",
    "recording_data",
    "write_recording",
]

#: Bumped if the on-disk recording shape ever changes (mirrors save.py's
#: and bundle.py's versioning).
RECORD_VERSION = 1

#: The conventional extension for a recorded path.
RECORD_SUFFIX = ".nanopath"

#: What a replay hands the prompt to end the game once the recording runs out
#: (or is lost). Taken from the engine's own quit control rather than spelled
#: again here, so the two cannot drift.
_QUIT_INPUT: Final[str] = QUIT.value


class ReplayError(Exception):
    """A recording could not be written, or could not be read back as a path."""


#: Shape checks for a recording's JSON. A recording is produced by the tool and
#: read back by it, so -- like a save file -- its problems are the player's,
#: not the story author's, and get their own exception type.
_REPLAY_SHAPE: Final = ShapeChecker(ReplayError)

_STEP_KEYS: Final = {"scene", "choice", "label"}
_ENVELOPE_KEYS: Final = {"version", "title", "recorded_at", "start", "ending", "steps"}


def _now_stamp() -> str:
    """A compact, human-readable UTC timestamp for the moment of recording."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True)
class Step:
    """One recorded selection: a scene, and the authored index chosen in it.

    ``label`` is the choice's text as it read when the path was recorded. It is
    purely descriptive -- a recording of bare numbers says nothing about the
    path it describes -- and is never compared on replay, because rewording a
    choice is a legitimate edit. It is quoted back when a step goes wrong.
    """

    scene: str
    choice: int
    label: str = ""

    @classmethod
    def from_dict(cls, raw: Any, ordinal: int) -> Step:
        """Parse one step of a recording, ``ordinal`` naming it in messages."""
        what = f"recording step {ordinal}"
        data = _REPLAY_SHAPE.ensure_dict(raw, what)
        _REPLAY_SHAPE.check_keys(data, _STEP_KEYS, what)
        number = _REPLAY_SHAPE.ensure_number(data.get("choice"), f"{what} 'choice'")
        index = int(number)
        if index != number or index < 0:
            raise ReplayError(f"{what} 'choice' must be a whole number from 0 up")
        return cls(
            scene=_REPLAY_SHAPE.ensure_str(data.get("scene"), f"{what} 'scene'"),
            choice=index,
            label=_REPLAY_SHAPE.ensure_str(data.get("label", ""), f"{what} 'label'"),
        )


@dataclass(frozen=True)
class Recording:
    """A played path: where it began, what was chosen, and where it ended.

    ``title`` and ``recorded_at`` are descriptive metadata (and may be absent),
    as they are in a save file; ``start``, ``ending`` and ``steps`` are what a
    replay actually checks.
    """

    start: str
    ending: str
    steps: tuple[Step, ...] = ()
    title: str | None = None
    recorded_at: str | None = None


def _optional_str(value: Any, what: str) -> str | None:
    """Like ``ensure_str``, but an absent field is allowed (metadata only)."""
    return None if value is None else _REPLAY_SHAPE.ensure_str(value, what)


def recording_data(recording: Recording) -> dict[str, Any]:
    """Serialize ``recording`` to the JSON shape :func:`parse_recording` reads."""
    return {
        "version": RECORD_VERSION,
        "title": recording.title,
        "recorded_at": recording.recorded_at,
        "start": recording.start,
        "ending": recording.ending,
        "steps": [
            {"scene": step.scene, "choice": step.choice, "label": step.label}
            for step in recording.steps
        ],
    }


def parse_recording(data: Any) -> Recording:
    """Rebuild a :class:`Recording` from parsed JSON, validating its envelope."""
    envelope = _REPLAY_SHAPE.ensure_dict(data, "recording")
    _REPLAY_SHAPE.check_keys(envelope, _ENVELOPE_KEYS, "recording")
    _REPLAY_SHAPE.ensure_version(envelope.get("version"), RECORD_VERSION, "recording")
    steps_raw = _REPLAY_SHAPE.ensure_list(
        envelope.get("steps", []), "recording 'steps'"
    )
    return Recording(
        start=_REPLAY_SHAPE.ensure_str(envelope.get("start"), "recording 'start'"),
        ending=_REPLAY_SHAPE.ensure_str(envelope.get("ending"), "recording 'ending'"),
        steps=tuple(
            Step.from_dict(raw, ordinal)
            for ordinal, raw in enumerate(steps_raw, start=1)
        ),
        title=_optional_str(envelope.get("title"), "recording 'title'"),
        recorded_at=_optional_str(
            envelope.get("recorded_at"), "recording 'recorded_at'"
        ),
    )


def write_recording(recording: Recording, path: Path) -> None:
    """Write ``recording`` to ``path`` as versioned JSON."""
    text = json.dumps(recording_data(recording), indent=2) + "\n"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as err:
        raise ReplayError(f"could not write recording {path}: {err}") from err


def read_recording(path: Path) -> Recording:
    """Read and parse the recording at ``path``."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as err:
        raise ReplayError(f"no recording at {path}") from err
    # UnicodeDecodeError is a ValueError, not an OSError, so it needs its own arm.
    except (OSError, UnicodeDecodeError) as err:
        raise ReplayError(f"could not read {path}: {err}") from err
    try:
        # A hand-edited recording with a repeated key would otherwise keep only
        # the last one, quietly replaying a path the file does not read as holding.
        data = json.loads(
            text, object_pairs_hook=_REPLAY_SHAPE.duplicate_key_hook("recording")
        )
    # JSONDecodeError is a ValueError; deeply nested JSON raises RecursionError.
    except (ValueError, RecursionError) as err:
        raise ReplayError(f"recording is not valid JSON ({err})") from err
    return parse_recording(data)


def _step_name(step: Step, ordinal: int) -> str:
    """How a step is named in a divergence message, quoting its label if it has
    one. (Both arms are asserted in test_replay.py -- branch coverage cannot see
    a conditional expression.)"""
    return f"step {ordinal} ({step.label!r})" if step.label else f"step {ordinal}"


class Recorder:
    """A ``read_line`` wrapper that notes every choice the player takes.

    It reads the current scene and offered choices from the live game on each
    read, resolves the typed token through the engine's own
    :func:`~nanorpg.engine.input.parse_input` (so a command word is never
    mistaken for a choice), and stores the *authored* index rather than the
    position it was displayed at.
    """

    def __init__(self, game: Game, read: Callable[[str], str]) -> None:
        self._game = game
        self._read = read
        self._registry = build_registry(game.commands)
        self._steps: list[Step] = []
        # The scene the last recorded step leads to. Anything that rewinds play
        # -- undo's `back`, `load`, `reset` -- lands somewhere else, and the
        # trail stops being a straight line from `start`. Which recorded steps
        # a rewind undid cannot be recovered from a scene id alone (a story that
        # loops a -> b -> a is genuinely ambiguous), so the break is reported
        # rather than guessed at.
        self._expected = game.story.start
        self._broken_at: int | None = None

    def __call__(self, prompt_text: str) -> str:
        raw = self._read(prompt_text)
        scene_id = self._game.state.scene
        scene = self._game.story.scenes[scene_id]
        choices = available_choices(scene, self._game.state)
        result = parse_input(raw, len(choices), self._registry)
        if isinstance(result, int):
            if scene_id != self._expected and self._broken_at is None:
                self._broken_at = len(self._steps) + 1
            index, choice = choices[result]
            self._steps.append(Step(scene_id, index, choice.label))
            self._expected = choice.goto
        return raw

    @property
    def broken_at(self) -> int | None:
        """The step at which play rewound, or ``None`` if the path is straight."""
        return self._broken_at

    def recording(self) -> Recording:
        """The path recorded so far, ending wherever play currently stands."""
        return Recording(
            start=self._game.story.start,
            ending=self._game.state.scene,
            steps=tuple(self._steps),
            title=self._game.story.title,
            recorded_at=_now_stamp(),
        )


class Replayer:
    """A ``read_line`` that drives the loop from a :class:`Recording`.

    Each read answers with the position the recorded choice currently occupies,
    so the loop plays exactly as it would for a person. When the recording runs
    out -- or stops matching the story -- it answers ``quit`` instead, and
    :meth:`outcome` reports what happened.
    """

    def __init__(self, game: Game, recording: Recording) -> None:
        self._game = game
        self._recording = recording
        self._position = 0
        self._failure: str | None = None
        # A recording of another story -- or of this one before its start moved
        # -- cannot be walked meaningfully, and its steps might even line up by
        # accident, so the mismatch is the result rather than a footnote.
        if recording.start != game.story.start:
            self._failure = (
                f"the recording starts in scene {recording.start!r}, "
                f"but the story starts in scene {game.story.start!r}"
            )

    def __call__(self, _prompt_text: str) -> str:
        if self._failure is not None or self._position >= len(self._recording.steps):
            return _QUIT_INPUT
        step = self._recording.steps[self._position]
        where = _step_name(step, self._position + 1)
        scene_id = self._game.state.scene
        if step.scene != scene_id:
            self._failure = (
                f"{where}: the recording is in scene {step.scene!r}, "
                f"but play is in scene {scene_id!r}"
            )
            return _QUIT_INPUT
        scene = self._game.story.scenes[scene_id]
        for position, (index, _choice) in enumerate(
            available_choices(scene, self._game.state)
        ):
            if index == step.choice:
                self._position += 1
                return str(position + 1)
        self._failure = (
            f"{where}: choice {step.choice} of scene {scene_id!r} is not available"
        )
        return _QUIT_INPUT

    def outcome(self) -> str | None:
        """What went wrong, or ``None`` if the replay matched the recording.

        Called once play has finished. A replay that walked every step still
        fails if it did not arrive where the recording says it should -- that
        is the one assertion a recording can make which survives content edits.
        """
        if self._failure is not None:
            return self._failure
        scene = self._game.state.scene
        if scene != self._recording.ending:
            return (
                f"the recording ends in scene {self._recording.ending!r}, "
                f"but play ended in scene {scene!r}"
            )
        return None
