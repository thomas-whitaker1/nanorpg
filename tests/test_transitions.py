"""Walk the scene graph through the real game loop, plus save/load round-trips."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from nanorpg.engine.extensions import default_addons
from nanorpg.engine.game import Game
from nanorpg.engine.models import Choice, Condition, Effect, Scene, Story
from nanorpg.engine.renderer import Renderer


def make_story() -> Story:
    scenes = {
        "clearing": Scene(
            "clearing",
            "A mossy clearing; a lantern rests on a stump.",
            (
                Choice(
                    "Take the lantern",
                    "clearing",
                    effect=Effect(add_items=("lantern",)),
                    once=True,
                ),
                Choice(
                    "Descend into the cellar",
                    "cellar",
                    condition=Condition(items=("lantern",)),
                ),
                Choice("Walk home", "home"),
            ),
        ),
        "cellar": Scene(
            "cellar",
            "Lantern-light on old stone.",
            (Choice("Climb back up", "clearing"),),
        ),
        "home": Scene("home", "You wander home as dusk settles."),  # ending
    }
    return Story(title="Walk", start="clearing", scenes=scenes, art={})


def scripted_reader(inputs: Iterable[str]) -> Callable[[str], str]:
    """A read function feeding ``inputs``, then 'quit' forever (safety net)."""
    iterator = iter(inputs)

    def read(_prompt: str) -> str:
        try:
            return next(iterator)
        except StopIteration:
            return "quit"

    return read


def play(story: Story, inputs: Iterable[str], *, save_path: Path | None = None) -> Game:
    game, _output = play_capturing(story, inputs, save_path=save_path)
    return game


def play_capturing(
    story: Story, inputs: Iterable[str], *, save_path: Path | None = None
) -> tuple[Game, str]:
    buf = io.StringIO()
    # Addons are now opt-in, so these behavior tests ask for the classic set
    # (undo + locked hints) explicitly; bare-game tests construct Game directly.
    game = Game(
        story,
        renderer=Renderer(buf, color=False, clear=False),
        read_line=scripted_reader(inputs),
        save_path=save_path,
        addons=default_addons(),
    )
    game.run()
    return game, buf.getvalue()


def test_walks_graph_to_an_ending() -> None:
    # take lantern (1), descend (1), climb up (1), walk home (2), then quit.
    game = play(make_story(), ["1", "1", "1", "2"])
    assert game.state.scene == "home"
    assert game.state.inventory == ["lantern"]


def test_once_choice_is_consumed_after_being_taken() -> None:
    game = play(make_story(), ["1"])  # take the lantern, then auto-quit
    assert "clearing#0" in game.state.consumed
    assert game.state.inventory == ["lantern"]


def test_gated_choice_only_renders_once_unlocked() -> None:
    buf = io.StringIO()
    game = Game(
        make_story(),
        renderer=Renderer(buf, color=False, clear=False),
        read_line=scripted_reader(["1"]),  # take the lantern, then quit
    )
    game.run()
    output = buf.getvalue()
    # The first render (before taking the lantern) must not offer the cellar;
    # a later render, after the lantern is in hand, does.
    first_render = output.split("Take the lantern")[0]
    assert "Descend into the cellar" not in first_render
    assert "Descend into the cellar" in output


def test_bad_input_reprompts_with_the_command_hint() -> None:
    # The hinted half of the re-prompt guidance is reachable only through the
    # loop -- `game` is the only caller that supplies a `command_hint` -- and it
    # is a conditional expression, so no coverage metric can stand in for this.
    # Two choices are offered here: the cellar stays gated without the lantern.
    _game, output = play_capturing(make_story(), ["nonsense", "2"])
    assert "Enter a number from 1 to 2, or 'help' for commands." in output


def test_bad_input_at_an_ending_reprompts_with_the_command_hint() -> None:
    # Same hint, ending side: no choices are offered, so the guidance is the
    # ending notice plus how to reach the commands that still work.
    _game, output = play_capturing(make_story(), ["2", "nonsense"])
    assert "This is an ending. Type 'help' for commands." in output


def test_locked_choice_is_shown_until_unlocked() -> None:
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
                    "Open the gate",
                    "beyond",
                    condition=Condition(items=("key",)),
                    locked="The gate is locked; you need a key.",
                ),
            ),
        ),
        "beyond": Scene("beyond", "Past the gate."),  # ending
    }
    story = Story(title="Gate", start="gate", scenes=scenes, art={})
    _game, output = play_capturing(story, ["1", "quit"])  # take key, then quit
    # The selectable "Open the gate" only appears after the key is taken; split
    # the transcript there to separate the locked render from the unlocked one.
    before, after = output.split("1) Open the gate")
    assert "The gate is locked; you need a key." in before  # shown while barred
    assert "The gate is locked; you need a key." not in after  # gone once unlocked


def test_back_undoes_the_last_choice() -> None:
    # Take the lantern (mutates state and stays in the clearing), then step back.
    game = play(make_story(), ["1", "back"])
    assert game.state.scene == "clearing"
    assert game.state.inventory == []  # pickup undone
    assert game.state.consumed == set()  # `once` consumption undone


def test_back_with_no_history_is_reported() -> None:
    _game, output = play_capturing(make_story(), ["back", "quit"])
    assert "nowhere to go back" in output


def test_load_clears_the_back_history(tmp_path: Path) -> None:
    save_file = tmp_path / "slot.nanosave"
    play(make_story(), ["1", "1", "save"], save_path=save_file)  # save in the cellar

    # Take a step (creating history), then load (which jumps), then try to back.
    _game, output = play_capturing(
        make_story(), ["1", "load", "back", "quit"], save_path=save_file
    )
    assert "nowhere to go back" in output  # the pre-load snapshot was discarded


def test_reset_returns_to_start_with_fresh_state() -> None:
    # Take the lantern, descend to the cellar, then reset.
    game = play(make_story(), ["1", "1", "reset"])
    assert game.state.scene == "clearing"  # back at the opening scene
    assert game.state.inventory == []  # state wiped
    assert game.state.consumed == set()


def test_reset_can_be_undone_with_back() -> None:
    # Reset, then back: the pre-reset state (in the cellar, holding the lantern).
    game = play(make_story(), ["1", "1", "reset", "back"])
    assert game.state.scene == "cellar"
    assert game.state.inventory == ["lantern"]


def test_help_command_shows_command_list_without_moving() -> None:
    game, output = play_capturing(make_story(), ["help", "quit"])
    assert "Commands:" in output
    # Base commands lead; the undo addon's `back` trails, before the core quit.
    assert "reset / save / load / inventory / help / back / quit" in output
    assert game.state.scene == "clearing"  # help does not change scene


def test_bare_game_ignores_meta_commands_but_still_quits() -> None:
    # With no commands and no addons, 'reset' is just an unknown word; play
    # continues, and the undo addon never records anything.
    buf = io.StringIO()
    game = Game(
        make_story(),
        renderer=Renderer(buf, color=False, clear=False),
        read_line=scripted_reader(["reset", "1", "quit"]),
        commands=[],
        addons=[],
    )
    game.run()
    assert game.state.scene == "clearing"  # 'reset' did nothing
    assert game.state.inventory == ["lantern"]  # the '1' still took the lantern


def test_prompt_hint_names_a_command_generically_without_help() -> None:
    # Commands present but `help` disabled: the prompt advertises that commands
    # exist without pointing at a `help` listing that is not offered.
    from nanorpg.engine.extensions import RESET

    buf = io.StringIO()
    game = Game(
        make_story(),
        renderer=Renderer(buf, color=False, clear=False),
        read_line=scripted_reader(["quit"]),
        commands=[RESET],
        addons=[],
    )
    game.run()
    output = buf.getvalue()
    assert "(type a number, or a command)" in output
    assert "help" not in output


def test_disabling_undo_addon_removes_back_and_snapshots() -> None:
    # One switch: with the undo addon off, `back` is unknown and nothing is
    # recorded, so even after a step there is nothing to go back to.
    buf = io.StringIO()
    game = Game(
        make_story(),
        renderer=Renderer(buf, color=False, clear=False),
        read_line=scripted_reader(["1", "back", "quit"]),
        addons=[],
    )
    game.run()
    output = buf.getvalue()
    assert game.state.inventory == ["lantern"]  # the step happened
    # 'back' was not a command; it was rejected as invalid input, not acted on.
    assert "nowhere to go back" not in output


def test_save_then_load_round_trips_through_the_loop(tmp_path: Path) -> None:
    save_file = tmp_path / "slot.nanosave"

    # Take the lantern, descend to the cellar, save there, then quit.
    play(make_story(), ["1", "1", "save"], save_path=save_file)
    assert save_file.exists()

    # Fresh game: load immediately. State should jump to the saved cellar.
    loaded = play(make_story(), ["load"], save_path=save_file)
    assert loaded.state.scene == "cellar"
    assert loaded.state.inventory == ["lantern"]
    assert "clearing#0" in loaded.state.consumed


def test_load_notice_reports_when_the_save_was_made(tmp_path: Path) -> None:
    save_file = tmp_path / "slot.nanosave"
    play(make_story(), ["1", "save"], save_path=save_file)
    _game, output = play_capturing(make_story(), ["load", "quit"], save_path=save_file)
    assert "Loaded your saved game (saved" in output
    assert "UTC)" in output


def test_save_failure_is_reported_without_crashing(tmp_path: Path) -> None:
    # Parent directory does not exist -> save_game raises -> loop shows a notice.
    bad_path = tmp_path / "no_such_dir" / "slot.nanosave"
    _game, output = play_capturing(make_story(), ["save"], save_path=bad_path)
    assert "Could not save" in output
    assert not bad_path.exists()


def test_load_failure_is_reported_without_crashing(tmp_path: Path) -> None:
    _game, output = play_capturing(
        make_story(), ["load"], save_path=tmp_path / "absent.nanosave"
    )
    assert "Could not load" in output


def write_save(path: Path, **fields: Any) -> Path:
    """Write a save file directly, so a test can craft fields the engine never would."""
    data: dict[str, Any] = {
        "version": 2,
        "title": "Walk",
        "saved_at": "2026-01-01 00:00 UTC",
        "scene": "clearing",
        "flags": [],
        "inventory": [],
        "vars": {},
        "consumed": [],
    }
    data.update(fields)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_drops_stale_once_markers(tmp_path: Path) -> None:
    # 'clearing#0' is a real one-time choice and survives; 'clearing#2' names a
    # real choice that is not `once`, and 'ghost#0' names no scene at all --
    # neither is a key this engine could have written for this story.
    save_file = write_save(
        tmp_path / "slot.nanosave",
        consumed=["clearing#0", "clearing#2", "ghost#0"],
    )
    game, output = play_capturing(make_story(), ["load", "quit"], save_path=save_file)
    assert game.state.consumed == {"clearing#0"}
    assert "Ignored 2 stale one-time markers." in output


def test_load_reports_a_single_stale_marker_in_the_singular(tmp_path: Path) -> None:
    save_file = write_save(tmp_path / "slot.nanosave", consumed=["ghost#0"])
    _game, output = play_capturing(make_story(), ["load", "quit"], save_path=save_file)
    assert "Ignored 1 stale one-time marker." in output


def test_load_notice_omits_the_timestamp_when_the_save_has_none(
    tmp_path: Path,
) -> None:
    # The `saved_at` metadata is optional, so the notice's other arm must render.
    save_file = write_save(tmp_path / "slot.nanosave", saved_at=None)
    _game, output = play_capturing(make_story(), ["load", "quit"], save_path=save_file)
    assert "Loaded your saved game." in output
    assert "(saved" not in output


def test_load_from_foreign_save_is_rejected(tmp_path: Path) -> None:
    save_file = tmp_path / "slot.nanosave"
    # Save while playing one story...
    other = Story(
        title="Other",
        start="elsewhere",
        scenes={"elsewhere": Scene("elsewhere", "A different tale.")},
        art={},
    )
    play(other, ["save"], save_path=save_file)

    # ...then try to load it into a story that has no 'elsewhere' scene.
    game = play(make_story(), ["load"], save_path=save_file)
    assert game.state.scene == "clearing"  # load refused; stayed put
