"""The play loop: render a scene, read a choice, mutate state, transition.

The loop is content-agnostic. It resolves the current scene id from
:class:`GameState`, asks the renderer to draw it and the input layer to read a
selection, applies the chosen effect, records ``once``, and follows ``goto``. A
scene with no currently-valid choices is an ending.

The loop natively handles only choice numbers and quitting. Every meta-command
(save/load/reset/help) is an opt-in :class:`Command`, and stateful,
lifecycle-aware features (undo) are :class:`Addon`\\ s -- both composed in via
constructor arguments (see :mod:`nanorpg.engine.extensions`). The loop calls each
addon's hooks at fixed moments but knows nothing of what they do. Pass
``commands=[], addons=[]`` for a bare game.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from nanorpg.engine.extensions import (
    DEFAULT_COMMANDS,
    Addon,
    Command,
    CommandContext,
    Control,
    build_registry,
)
from nanorpg.engine.input import prompt
from nanorpg.engine.models import Story
from nanorpg.engine.prose import presented
from nanorpg.engine.renderer import Renderer
from nanorpg.engine.save import DEFAULT_SAVE_FILE
from nanorpg.engine.state import (
    available_choices,
    commit_choice,
    start_state,
)

__all__ = ["Game"]


class Game:
    """Owns a story, the player's state, and the render/input loop."""

    def __init__(
        self,
        story: Story,
        *,
        renderer: Renderer | None = None,
        read_line: Callable[[str], str] | None = None,
        save_path: Path | None = None,
        commands: Sequence[Command] | None = None,
        addons: Sequence[Addon] | None = None,
    ) -> None:
        self.story = story
        self.renderer = renderer if renderer is not None else Renderer()
        # Resolve `input` lazily so it stays patchable (and injectable in tests).
        self.read_line = read_line if read_line is not None else input
        self.save_path = save_path if save_path is not None else Path(DEFAULT_SAVE_FILE)
        # Addons are opt-in: none unless requested. A CLI-launched game gets the
        # set its meta.json declares; an embedder passes them (or default_addons()
        # for the classic set). `addons=None` and `[]` alike yield a bare game.
        self.addons: tuple[Addon, ...] = () if addons is None else tuple(addons)
        base = DEFAULT_COMMANDS if commands is None else commands
        # Addon-contributed commands (e.g. undo's `back`) extend the base set and
        # trail it in the help listing.
        self.commands: tuple[Command, ...] = (
            *base,
            *(command for addon in self.addons for command in addon.commands),
        )
        self._registry = build_registry(self.commands)
        # How the prompt advertises that meta-commands exist. Derived from the
        # enabled set so a bare game never points at a `help` it doesn't have.
        if "help" in self._registry:
            self._command_hint = "'help' for commands"
        elif self.commands:
            self._command_hint = "a command"
        else:
            self._command_hint = ""
        self.state = start_state(story)
        self._notice: str | None = None

    def run(self) -> None:
        """Play until the user quits."""
        while True:
            scene = self.story.scenes[self.state.scene]
            art = self.story.art.get(scene.art) if scene.art is not None else None
            # The scene as the player reads it here: paragraphs and terms
            # resolved. Its choices are the scene's own, labels filled in.
            shown = presented(scene, self.state, self.story.terms)
            choices = available_choices(shown, self.state)

            notice, self._notice = self._notice, None
            header = [
                line for addon in self.addons for line in addon.header_lines(self.state)
            ]
            notes = [
                note
                for addon in self.addons
                for note in addon.choice_notes(shown, self.state)
            ]
            self.renderer.render_scene(
                self.story.title,
                shown,
                art,
                choices,
                locked=notes,
                notice=notice,
                header_lines=header,
                command_hint=self._command_hint,
            )

            result = prompt(
                len(choices),
                self._registry,
                read=self.read_line,
                on_error=self.renderer.show_error,
                prompt_text=self.renderer.prompt_text(),
                command_hint=self._command_hint,
            )
            match result:
                case Control.QUIT:
                    return
                case Command():
                    self._run_command(result)
                case _:
                    # `prompt` returns int | Command | Control and Control has
                    # only QUIT, so the remainder is a choice position -- a
                    # wildcard, not `case int()`, because the latter leaves an
                    # unreachable no-match arc the branch gate would flag.
                    # Let addons (e.g. undo) snapshot before state is mutated.
                    for addon in self.addons:
                        addon.before_transition(self.state)
                    index, choice = choices[result]
                    commit_choice(scene, index, self.state)
                    self.state.scene = choice.goto

    def _run_command(self, command: Command) -> None:
        """Hand a command a per-turn context, with addon hooks around it."""
        for addon in self.addons:
            addon.before_command(command, self.state)
        ctx = CommandContext(
            story=self.story,
            save_path=self.save_path,
            state=self.state,
            commands=self.commands,
        )
        command.run(ctx)
        self.state = ctx.state
        self._notice = ctx.notice
        for addon in self.addons:
            addon.after_command(command, self.state)
