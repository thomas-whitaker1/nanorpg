"""The ``save`` and ``load`` commands: persist and restore the game.

Both wrap :mod:`nanorpg.engine.save`, turning a :class:`SaveError` into a player
notice rather than a crash. A load refuses a save whose scene is not part of the
current story, and drops one-time markers the story no longer recognizes.
Invalidating the undo timeline after a load is the undo addon's concern, so
these commands stay history-agnostic.
"""

from __future__ import annotations

from nanorpg.engine.extensions.base import Command, CommandContext
from nanorpg.engine.models import Story
from nanorpg.engine.save import SaveError, load_game, save_game
from nanorpg.engine.state import GameState, choice_key

__all__ = ["LOAD", "SAVE"]


def _save(ctx: CommandContext) -> None:
    try:
        save_game(ctx.state, ctx.save_path, title=ctx.story.title)
    except SaveError as err:
        ctx.notice = f"Could not save: {err}"
    else:
        ctx.notice = f"Saved to {ctx.save_path}."


def _live_once_keys(story: Story) -> set[str]:
    """Every ``once`` key ``story`` can actually produce.

    ``commit_choice`` records a key only for a choice marked ``once``, so a
    ``consumed`` entry naming anything else was not written by this engine
    against this story.
    """
    return {
        choice_key(scene.id, index)
        for scene in story.scenes.values()
        for index, choice in enumerate(scene.choices)
        if choice.once
    }


def _prune_consumed(state: GameState, story: Story) -> int:
    """Drop unrecognized ``once`` markers from ``state``; return how many went.

    A marker the current story cannot produce means the save has drifted from
    the content: a choice lost its ``once``, the scene's choices were renumbered,
    or the save was made with an expansion that is not loaded now. Silently
    honoring it would bar a choice the player can no longer see is barred.
    """
    stale = state.consumed - _live_once_keys(story)
    state.consumed -= stale
    return len(stale)


def _load(ctx: CommandContext) -> None:
    try:
        loaded = load_game(ctx.save_path)
    except SaveError as err:
        ctx.notice = f"Could not load: {err}"
        return
    if loaded.state.scene not in ctx.story.scenes:
        ctx.notice = "That save does not belong to this story."
        return
    dropped = _prune_consumed(loaded.state, ctx.story)
    ctx.state = loaded.state
    when = f" (saved {loaded.saved_at})" if loaded.saved_at else ""
    stale = ""
    if dropped:
        suffix = "" if dropped == 1 else "s"
        stale = f" Ignored {dropped} stale one-time marker{suffix}."
    ctx.notice = f"Loaded your saved game{when}.{stale}"


SAVE = Command(name="save", aliases=frozenset({"save"}), run=_save)
LOAD = Command(name="load", aliases=frozenset({"load"}), run=_load)
