"""Validate a loaded :class:`Story` graph before play begins.

Fatal problems (a missing start scene, a dangling ``goto``, a referenced art
file that was not loaded, a ``{term}`` in prose that ``meta.json`` does not
declare, a region exit that names no scene) raise :class:`ValidationError`
with every problem listed at once.
Unreachable scenes are reported as non-fatal warnings: they do not break play,
but an author probably wants to know.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterator

from nanorpg.engine.models import Problem, Scene, Story, ValidationError, term_refs


def validate(story: Story) -> list[str]:
    """Check ``story`` and return a list of non-fatal warnings.

    Raises :class:`ValidationError` (listing all problems) if any link is
    broken; its ``problems`` carry a code and the scene/choice each concerns.
    The returned warnings list contains unreachable-scene notices.
    """
    problems: list[Problem] = []

    if story.start not in story.scenes:
        problems.append(
            Problem(
                f"start scene '{story.start}' does not exist",
                code="missing-start",
                scene=story.start,
            )
        )

    for scene_id, scene in story.scenes.items():
        if scene.art is not None and scene.art not in story.art:
            problems.append(
                Problem(
                    f"scene '{scene_id}' art '{scene.art}' file not found",
                    code="missing-art",
                    scene=scene_id,
                )
            )
        for index, choice in enumerate(scene.choices):
            if choice.goto not in story.scenes:
                problems.append(
                    Problem(
                        f"scene '{scene_id}' choice {index} "
                        f"-> goto '{choice.goto}' does not exist",
                        code="dangling-goto",
                        scene=scene_id,
                        choice=index,
                    )
                )
        if scene.region is not None:
            for exit_id in scene.region.exits:
                if exit_id not in story.scenes:
                    problems.append(
                        Problem(
                            f"scene '{scene_id}' region exit '{exit_id}' does "
                            "not exist",
                            code="region-missing-exit",
                            scene=scene_id,
                        )
                    )

    problems.extend(_unknown_terms(story))

    if problems:
        raise ValidationError(_format_errors(problems), problems)

    # Reachability is only meaningful once every link is known to resolve.
    return [f"unreachable scene '{scene_id}'" for scene_id in unreachable(story)]


def _prose(scene: Scene) -> Iterator[tuple[str, int | None, str]]:
    """Every string of ``scene`` that may use a term: (what, choice, text)."""
    yield "text", None, scene.text
    for index, paragraph in enumerate(scene.paragraphs):
        yield f"paragraph {index}", None, paragraph.text
    for index, choice in enumerate(scene.choices):
        yield f"choice {index} label", index, choice.label
        if choice.locked is not None:
            yield f"choice {index} 'locked'", index, choice.locked


def _unknown_terms(story: Story) -> list[Problem]:
    """A ``{name}`` in prose that no declared term answers to.

    Checked here rather than when a scene is parsed because the terms live in
    ``meta.json`` -- and an expansion's scenes may use the base story's terms,
    which only the merged story knows.
    """
    declared = sorted(term.name for term in story.terms)
    problems: list[Problem] = []
    for scene_id, scene in story.scenes.items():
        for what, choice, text in _prose(scene):
            for name in dict.fromkeys(term_refs(text)):
                if name in declared:
                    continue
                close = difflib.get_close_matches(name, declared, n=1)
                hint = f" (did you mean {{{close[0]}}}?)" if close else ""
                problems.append(
                    Problem(
                        f"scene '{scene_id}' {what} uses unknown term {{{name}}}"
                        f"{hint}; declare it in meta.json's 'terms', or write "
                        "{{ and }} for literal braces",
                        code="unknown-term",
                        scene=scene_id,
                        choice=choice,
                    )
                )
    return problems


def _format_errors(problems: list[Problem]) -> str:
    plural = "problem" if len(problems) == 1 else "problems"
    body = "\n".join(f"  - {problem.message}" for problem in problems)
    return f"story content has {len(problems)} {plural}:\n{body}"


def reachable_scenes(story: Story) -> set[str]:
    """Scene ids reachable from the start by following gotos, ignoring conditions.

    The single reachability traversal for the whole engine: this module reports
    what it misses as unreachable-scene warnings, and the offline analysis in
    :mod:`nanorpg.engine.analysis` contrasts it with what play actually reaches.
    Assumes every ``goto`` resolves, so call it only after the link checks in
    :func:`validate` have passed.
    """
    seen: set[str] = set()
    stack = [story.start]
    while stack:
        scene_id = stack.pop()
        if scene_id in seen:
            continue
        seen.add(scene_id)
        for choice in story.scenes[scene_id].choices:
            if choice.goto not in seen:
                stack.append(choice.goto)
    return seen


def unreachable(story: Story) -> list[str]:
    """Sorted ids of scenes no chain of gotos from the start leads to.

    The data behind :func:`validate`'s warnings, for a caller that wants ids
    rather than sentences. Same precondition as :func:`reachable_scenes`.
    """
    return sorted(set(story.scenes) - reachable_scenes(story))
