"""What the player reads: a scene's prose as the current state shapes it.

A scene's ``text`` is fixed, but its ``paragraphs`` each show only while their
condition holds, and any ``{term}`` in its prose reads as whichever case of the
term holds now -- so the words on screen depend on the player's state. That is
composed here, once, for every consumer that shows a scene -- the play loop and
the MCP server's ``play_path`` -- so they cannot disagree about what a player
sees.

All of this is cosmetic by design: nothing here changes which choices are
offered or what they do, which is why the ``--check`` walk never looks at it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from nanorpg.engine.models import Scene, Term, fill_terms
from nanorpg.engine.state import GameState, evaluate

__all__ = ["presented", "scene_text", "term_text", "term_values"]


def term_text(term: Term, state: GameState) -> str:
    """What ``term`` reads as in ``state``: its first case that holds, or else."""
    for case in term.cases:
        if evaluate(case.condition, state):
            return case.text
    return term.default


def term_values(terms: Sequence[Term], state: GameState) -> dict[str, str]:
    """Every term's current text, by name."""
    return {term.name: term_text(term, state) for term in terms}


def scene_text(scene: Scene, state: GameState, terms: Sequence[Term] = ()) -> str:
    """``scene``'s prose in ``state``: its text, then each paragraph that holds.

    Paragraphs follow in authored order, each as a paragraph of its own (a
    blank line before it). An empty base text -- an expansion's pure patch
    -- adds no blank line of its own. Terms are filled in.
    """
    parts = [scene.text] if scene.text else []
    parts.extend(p.text for p in scene.paragraphs if evaluate(p.condition, state))
    return fill_terms("\n\n".join(parts), term_values(terms, state))


def presented(scene: Scene, state: GameState, terms: Sequence[Term] = ()) -> Scene:
    """``scene`` as the player sees it in ``state``: one text, no paragraphs.

    What a renderer is handed. Terms are filled into the text, every choice
    label and ``locked`` hint. It keeps the scene's id, choices and gates, so
    :func:`~nanorpg.engine.state.available_choices` and addons that look at
    the scene (locked hints) work on it unchanged.
    """
    values = term_values(terms, state)
    choices = tuple(
        replace(
            choice,
            label=fill_terms(choice.label, values),
            locked=None if choice.locked is None else fill_terms(choice.locked, values),
        )
        for choice in scene.choices
    )
    return replace(
        scene,
        text=scene_text(scene, state, terms),
        paragraphs=(),
        choices=choices,
    )
