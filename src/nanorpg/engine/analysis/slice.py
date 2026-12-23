"""Slices: a story that forgets every key but a few, weakening as it goes.

``slice_story(story, keep)`` keeps the scene ids, choices and choice indices,
and forgets every flag, item, var and one-time bit outside ``keep`` in the
direction that can only *add* plays:

| Construct | In the slice |
| --- | --- |
| ``all``, ``none``, ``items`` | names outside ``keep`` removed |
| ``any``, ``count`` | kept only if every name is in ``keep``, else removed |
| ``vars`` checks | kept for vars in ``keep`` |
| ``when`` | treated like ``if`` |
| ``once`` | kept only if its consumed bit is in ``keep`` |
| effects | writes outside ``keep`` removed |
| ``initial`` | restricted to ``keep`` |

Every play of the story is a play of the slice: each real step is available
in the slice (a dropped conjunct can only make a condition easier) and the
kept keys evolve exactly as they do in play. So whatever a *completed* walk
of the slice never reaches, play never reaches either; and a route the slice
finds is a candidate, proved only by replaying it in the real engine.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from nanorpg.engine.analysis.domains import FLAG, ITEM, ONCE, Key
from nanorpg.engine.models import (
    Choice,
    Condition,
    Effect,
    InitialState,
    Scene,
    Story,
)
from nanorpg.engine.state import choice_key

__all__ = ["VAR", "Slicer", "choice_keys", "choice_reads", "slice_story"]

#: The kind of a var's key in a slice's key set (bits use FLAG, ITEM, ONCE).
VAR = "var"


def choice_reads(scene_id: str, index: int, choice: Choice) -> set[Key]:
    """Every key deciding whether ``choice`` is offered (its gates, its once bit)."""
    keys: set[Key] = set()
    for gate in choice.gates:
        keys |= {(FLAG, n) for n in gate.read_flags()}
        keys |= {(ITEM, n) for n in gate.read_items()}
        keys |= {(VAR, n) for n in gate.read_vars()}
    if choice.once:
        keys.add((ONCE, choice_key(scene_id, index)))
    return keys


def _condition(condition: Condition | None, keep: frozenset[Key]) -> Condition | None:
    if condition is None:
        return None

    def kept(kind: str, names: Iterable[str]) -> tuple[str, ...]:
        return tuple(n for n in names if (kind, n) in keep)

    any_flags = condition.any_flags
    if not all((FLAG, n) in keep for n in any_flags):
        any_flags = ()
    count = condition.count
    if count is not None and not (
        all((FLAG, n) in keep for n in count.flags)
        and all((ITEM, n) in keep for n in count.items)
    ):
        count = None
    sliced = Condition(
        all_flags=kept(FLAG, condition.all_flags),
        any_flags=any_flags,
        none_flags=kept(FLAG, condition.none_flags),
        items=kept(ITEM, condition.items),
        var_checks=tuple(c for c in condition.var_checks if (VAR, c.name) in keep),
        count=count,
    )
    return None if sliced == Condition() else sliced


def _effect(effect: Effect | None, keep: frozenset[Key]) -> Effect | None:
    if effect is None:
        return None
    return Effect(
        set_flags=tuple((n, v) for n, v in effect.set_flags if (FLAG, n) in keep),
        add_items=tuple(i for i in effect.add_items if (ITEM, i) in keep),
        remove_items=tuple(i for i in effect.remove_items if (ITEM, i) in keep),
        var_ops=tuple(op for op in effect.var_ops if (VAR, op.name) in keep),
    )


def choice_keys(scene_id: str, index: int, choice: Choice) -> set[Key]:
    """Every key ``choice`` reads or writes: what a slice may keep of it."""
    keys = choice_reads(scene_id, index, choice)
    effect = choice.effect
    if effect is not None:
        keys |= {(FLAG, n) for n, _v in effect.set_flags}
        keys |= {(ITEM, i) for i in (*effect.add_items, *effect.remove_items)}
        keys |= {(VAR, op.name) for op in effect.var_ops}
    return keys


def _slice_choice(
    scene_id: str, index: int, choice: Choice, kept: frozenset[Key]
) -> Choice:
    if kept.isdisjoint(choice_keys(scene_id, index, choice)):
        # Nothing of it is tracked: just the move.
        return Choice(choice.label, choice.goto)
    return Choice(
        choice.label,
        choice.goto,
        effect=_effect(choice.effect, kept),
        condition=_condition(choice.condition, kept),
        once=choice.once and (ONCE, choice_key(scene_id, index)) in kept,
        when=_condition(choice.when, kept),
    )


class Slicer:
    """Slices of one story, built fast: only the scenes the kept keys touch
    are rebuilt; every other scene is shared, its choices bare moves."""

    def __init__(self, story: Story) -> None:
        self.story = story
        self.bare = {
            sid: Scene(
                sid, scene.text, tuple(Choice(c.label, c.goto) for c in scene.choices)
            )
            for sid, scene in story.scenes.items()
        }
        self.touching: dict[Key, set[str]] = {}
        for sid, scene in story.scenes.items():
            for index, choice in enumerate(scene.choices):
                for key in choice_keys(sid, index, choice):
                    self.touching.setdefault(key, set()).add(sid)

    def slice(
        self,
        keep: Iterable[Key],
        *,
        within: frozenset[str] | None = None,
        start: str | None = None,
    ) -> Story:
        """The same story :func:`slice_story` builds -- or a corridor of it.

        With ``within``, only those scenes are kept, and a choice leading
        anywhere else leads to one choice-less scene instead (choice indices
        stay the authored ones). A route from ``start`` (default: the story's)
        to a target never leaves the scenes that both follow its start and
        lead to the target, so a corridor of those finds every such route.
        """
        kept = frozenset(keep)
        touched = set().union(*(self.touching.get(k, set()) for k in kept))
        ids = self.story.scenes if within is None else within
        scenes: dict[str, Scene] = {}
        for sid in ids:
            if sid in touched:
                scene = self.story.scenes[sid]
                choices = tuple(
                    _slice_choice(sid, index, choice, kept)
                    for index, choice in enumerate(scene.choices)
                )
                scenes[sid] = Scene(sid, scene.text, choices)
            else:
                scenes[sid] = self.bare[sid]
        if within is not None:
            out = _outside(self.story)
            for sid, scene in scenes.items():
                if any(c.goto not in within for c in scene.choices):
                    scenes[sid] = Scene(
                        sid,
                        scene.text,
                        tuple(
                            c if c.goto in within else replace(c, goto=out)
                            for c in scene.choices
                        ),
                    )
            scenes[out] = Scene(out, "")
        return Story(
            self.story.title,
            start or self.story.start,
            scenes,
            {},
            initial=_initial(self.story.initial, kept),
        )


def _initial(initial: InitialState, kept: frozenset[Key]) -> InitialState:
    return InitialState(
        flags=tuple(f for f in initial.flags if (FLAG, f) in kept),
        items=tuple(i for i in initial.items if (ITEM, i) in kept),
        vars=tuple((n, v) for n, v in initial.vars if (VAR, n) in kept),
    )


def slice_story(story: Story, keep: Iterable[Key]) -> Story:
    """``story`` tracking only the keys in ``keep`` (see the module docstring)."""
    kept = frozenset(keep)
    scenes = {
        scene_id: Scene(
            scene_id,
            scene.text,
            tuple(
                _slice_choice(scene_id, index, choice, kept)
                for index, choice in enumerate(scene.choices)
            ),
        )
        for scene_id, scene in story.scenes.items()
    }
    return Story(
        story.title, story.start, scenes, {}, initial=_initial(story.initial, kept)
    )


def _outside(story: Story) -> str:
    """A scene id no scene of ``story`` uses: where a corridor's ways out lead."""
    name = "~outside~"
    while name in story.scenes:
        name += "~"
    return name
