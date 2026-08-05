"""Validate a loaded :class:`Story` graph before play begins.

Fatal problems (a missing start scene, a dangling ``goto``, a referenced art
file that was not loaded) raise :class:`ValidationError` with every problem
listed at once. Unreachable scenes are reported as non-fatal warnings: they do
not break play, but an author probably wants to know.
"""

from __future__ import annotations

from nanorpg.engine.models import Story, ValidationError


def validate(story: Story) -> list[str]:
    """Check ``story`` and return a list of non-fatal warnings.

    Raises :class:`ValidationError` (listing all problems) if any link is
    broken. The returned warnings list contains unreachable-scene notices.
    """
    errors: list[str] = []

    if story.start not in story.scenes:
        errors.append(f"start scene '{story.start}' does not exist")

    for scene_id, scene in story.scenes.items():
        if scene.art is not None and scene.art not in story.art:
            errors.append(f"scene '{scene_id}' art '{scene.art}' file not found")
        for index, choice in enumerate(scene.choices):
            if choice.goto not in story.scenes:
                errors.append(
                    f"scene '{scene_id}' choice {index} "
                    f"-> goto '{choice.goto}' does not exist"
                )

    if errors:
        raise ValidationError(_format_errors(errors))

    # Reachability is only meaningful once every link is known to resolve.
    return _unreachable(story)


def _format_errors(errors: list[str]) -> str:
    plural = "problem" if len(errors) == 1 else "problems"
    body = "\n".join(f"  - {message}" for message in errors)
    return f"story content has {len(errors)} {plural}:\n{body}"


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


def _unreachable(story: Story) -> list[str]:
    unreachable = sorted(set(story.scenes) - reachable_scenes(story))
    return [f"unreachable scene '{scene_id}'" for scene_id in unreachable]
