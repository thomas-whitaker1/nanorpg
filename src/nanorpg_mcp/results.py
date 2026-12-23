"""The one response shape every tool returns, and the hints that fill it.

An agent -- especially a small one -- does best when every call answers in the
same shape and says what to do next. So every tool returns a plain dict built
here:

- ``ok`` -- whether the call did its job. ``False`` means it could not (a path
  that is not a story, a story that does not parse, a bad argument) and comes
  with an ``error`` sentence. A bad argument is also listed under
  ``problems``, coded like any other: a small model looks there.
- ``problems`` -- what is wrong with the *story*, each a record with a
  ``severity``, a stable ``code``, the ``scene``/``choice`` it concerns when
  known, the engine's own ``message`` verbatim, and a ``fix`` saying what to
  change. A story with problems is still an ``ok`` answer from a checker.
- ``next_steps`` -- short imperative sentences naming the tool to call next.

The engine's messages are never reworded: they name the offending scene, choice
and field, which is exactly what an agent needs. The ``fix`` is added *beside*
the message, keyed off the problem's ``code``, so the advice cannot drift from
what the engine actually checks.
"""

from __future__ import annotations

from collections.abc import Callable, Container, Iterable, Sequence
from pathlib import Path
from typing import Any, Final

from nanorpg.engine.analysis import Finding
from nanorpg.engine.models import ContentError, Problem, Story

__all__ = [
    "ArgumentError",
    "Result",
    "StoryPathError",
    "StoryProblems",
    "brief",
    "content_problems",
    "failure",
    "finding_problems",
    "guarded",
    "located_in",
    "problem",
    "resolve",
    "topic_for",
]

#: A tool's answer: always a JSON-ready dict.
Result = dict[str, Any]


class ArgumentError(Exception):
    """An argument does not name what the tool needs; not a story problem.

    Carries the ``next_steps`` that would get the call right, because the useful
    advice differs by argument (a missing story versus a misspelt scene id),
    and the ``code`` its problem record is filed under.
    """

    def __init__(
        self, message: str, next_steps: Sequence[str], code: str = "bad-argument"
    ) -> None:
        super().__init__(message)
        self.next_steps = list(next_steps)
        self.code = code


class StoryPathError(ArgumentError):
    """The path argument does not name a story the tool can use."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            [
                "Pass the path of a story directory (the folder holding "
                "meta.json), or create one with new_story."
            ],
            "not-a-story",
        )


class StoryProblems(Exception):
    """The story loaded but is too broken for this tool; ``problems`` say why.

    Raised with records already built (so a dangling ``goto`` fix can name the
    scene to write, which needs the parsed story the raiser holds).
    """

    def __init__(self, problems: list[Result]) -> None:
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = problems


def resolve(path: str) -> Path:
    """``path`` made absolute, so every answer names the file it means.

    A relative path resolves against the server's working directory, which an
    agent cannot see; echoing the absolute path back is how it finds out.
    """
    if not path.strip():
        raise StoryPathError("path is empty; pass the story directory's path")
    return Path(path).expanduser().resolve()


# --------------------------------------------------------------------------- #
# Fixes, keyed by problem code
# --------------------------------------------------------------------------- #

#: The reference topic that explains each part of a story. ``get_reference``
#: serves these; a fix that points at one names it so the agent can read just
#: that section.
_TOPIC_BY_WORD: Final = (
    ("condition", "conditions"),
    ("paragraph", "paragraphs"),
    ("term", "terms"),
    ("effect", "effects"),
    ("choice", "choices"),
    ("meta.json", "meta"),
    ("addon", "meta"),
    ("art", "art"),
)


def topic_for(message: str) -> str:
    """The reference topic most relevant to a parse error's ``message``."""
    for word, topic in _TOPIC_BY_WORD:
        if word in message:
            return topic
    return "scenes"


#: The fix for a string that is not printable ASCII, whatever field it is in.
_ASCII_FIX: Final = (
    "Replace that character with plain ASCII -- '--' for a dash, straight \" "
    "and ' quotes, '...' for an ellipsis -- and write the scene again."
)


#: How to hand the checker a route it could not find itself.
_WITNESS_HOW: Final = (
    ": call generate_witnesses, which searches the game for such routes and "
    "saves them (check_story replays them every time). If it finds none, "
    "play there with play_path (to=<a scene on the way> finds a route to "
    "that scene) and save the choice list with save_witness."
)


def _fix(code: str, scene: str | None, message: str, goto: str | None) -> str:
    """What to change to clear a problem of ``code``, as one sentence."""
    if code == "invalid-content" and (
        "non-ASCII" in message or "control character" in message
    ):
        return _ASCII_FIX
    where = f"scene '{scene}'" if scene is not None else "the story"
    target = f"scene '{goto}'" if goto is not None else "the missing scene"
    fixes: dict[str, str] = {
        "bad-argument": (
            "Change the argument the message names and call the tool again; "
            "next_steps says what it takes."
        ),
        "not-a-story": (
            "Pass the path of a story directory (the folder holding "
            "meta.json), or create one with new_story."
        ),
        "unknown-scene": (
            "Use a scene id the story has (story_overview lists them; the "
            "message suggests close ones), or write the scene first."
        ),
        "unknown-region": (
            "A region's id is its entry scene's id: pick one the story "
            "declares (the message suggests close ones), or declare it with "
            "write_scene(region=...) on the entry."
        ),
        "invalid-content": (
            "Correct the field the message names and write the scene again; "
            f"get_reference(topic='{topic_for(message)}') shows the exact shape."
        ),
        "duplicate-scene": (
            f"Scene ids are global across every scene file: rename one '{scene}' "
            "or delete the duplicate."
        ),
        "missing-start": (
            f"Write scene '{scene}' with write_scene, or point meta.json's start "
            "at an existing scene with set_story_info."
        ),
        "missing-art": (
            f"Add the art with write_art, or write {where} again without 'art'."
        ),
        "dangling-goto": (
            f"Write {target} with write_scene, or change the choice's goto "
            "to a scene that exists."
        ),
        "unreachable-scene": (
            f"Nothing links to {where}: add a choice whose goto is '{scene}', or "
            "delete it with delete_scene."
        ),
        "no-ending": (
            "Add an ending (a scene with no choices) and a reachable choice "
            "whose goto is that scene."
        ),
        "softlock": (
            f"Every choice in {where} can be gated out on arrival: add a choice "
            "without an 'if', or make sure one gate always holds when the "
            "player can arrive."
        ),
        "dead-choice": (
            f"This choice's 'if' (or 'when') never holds when the player reaches "
            f"{where}: "
            "compare its flag/item/var names with what effects set "
            "(story_overview lists them). A var reads 0 until something sets "
            "it -- give it a starting value with set_story_info(initial=...) "
            "-- or drop the condition."
        ),
        "ghost-scene": (
            f"Every choice leading to {where} is gated out in play: loosen one "
            "of those conditions."
        ),
        "truncation": (
            "Raise max_states, or cap the var that counts up in a loop with an "
            "'if' so the walk can finish."
        ),
        "write-only-flag": (
            "If the flag should matter, gate a choice on it with 'if' (or "
            "show it on the status bar: the status addon's 'flags' option); if "
            "it is only bookkeeping, remove it from the effect."
        ),
        "read-never-set-flag": (
            "Probably a typo or a renamed flag: set it in some choice's effect, "
            "or fix the name in the 'if' (story_overview lists every flag)."
        ),
        "write-only-var": (
            "Compare the var in some choice's 'if', show it with the status "
            "addon, or stop writing it."
        ),
        "unsatisfiable-var-gate": (
            "No effect ever writes that var, so it stays 0: add an effect that "
            "changes it, or fix the var name."
        ),
        "unsatisfiable-count": (
            "Fewer of those flags/items can ever be set or held than the count "
            "needs: set more of them in some effect (or in the starting "
            "state), or lower the threshold."
        ),
        "count-out-of-reach": (
            "Every one could be set, but never enough of them together on the "
            "way here: make more of them reachable before this scene, lower the "
            "threshold, or check what runs out first (a var gate that stops "
            "the player collecting them?)."
        ),
        "wide-art": (
            "Shorten those lines: art renders verbatim, and a narrow terminal wraps it."
        ),
        "unshowable-locked": (
            "A 'locked' hint shows only while the choice's 'if' fails: move the "
            "requirement the player should see teased from 'when' into 'if', or "
            "drop 'locked'."
        ),
        "prose-reads-unset": (
            "Compare the name with what effects set (story_overview lists every "
            "flag, item and var): fix the spelling in the condition, or set it "
            "in some choice's effect."
        ),
        "unknown-term": (
            "Declare the term with set_story_info(terms=...) (story_overview "
            "lists the declared ones), fix its spelling in the text, or write "
            "{{ and }} for a literal brace."
        ),
        "unused-term": (
            "Write {name} in some scene's text, paragraph or choice label, or "
            "remove the term with set_story_info(terms=...)."
        ),
        "unreferenced-art": (
            "Name the art in a scene's 'art' field, or delete the art file."
        ),
        "repeated-prose": (
            "A player reads the same words twice: reword the passage in all "
            "but one of the scenes the message names (read_scene shows each). "
            "If the repeat is deliberate -- a refrain, a quoted letter -- add "
            "the passage to the story's refrains with set_story_info(refrains="
            "[...]) and it is no longer reported."
        ),
        "group-broken": (
            "A group in meta.json promises at most one (or exactly one) of its "
            "members is ever set, and this choice or the starting state breaks "
            "that: do what the message says -- gate the choice so it cannot "
            "fire while another member is set, or clear the others in the "
            "same effect -- or fix the group with set_story_info(groups=...)."
        ),
        "not-total": (
            f"In the state the message names, every choice of {where} is "
            "gated out, so a player arriving like that is stranded. Add a "
            "choice with no condition (a way back), widen a gate to cover that "
            "case (end a ladder of eq gates with gte), declare a group that "
            "makes the state impossible, or declare a region that rules it out."
        ),
        "region": (
            "Read the message: it names the region and what to change in its "
            "declaration (write_scene on the entry scene, region=...)."
        ),
        "region-side-entry": (
            "A region is proved from its entry, so every way in must lead to "
            "the entry: point that choice at the entry, or end the region "
            "before the scene it leads to (add that scene to the region's "
            "exits) with write_scene on the entry."
        ),
        "region-undeclared-read": (
            "The region reads this on arrival but does not say so, so it is "
            "not checked: paste the 'reads' value the message gives into the "
            "region (write_scene on the entry scene, region=...)."
        ),
        "region-unused-read": (
            "Nothing in the region reads this before overwriting it: paste the "
            "'reads' value the message gives into the region."
        ),
        "region-assume-unmet": (
            "A way into the region can arrive in a state its 'assume' rules "
            "out: add a condition to that choice so it cannot (often a copy "
            "of the assume), set what the assume needs in its effect, or "
            "loosen the region's assume."
        ),
        "region-var-unbounded": (
            "The region changes this var, so it is checked from every value "
            "it can arrive with: bound it in the region's 'assume' (e.g. "
            '"vars": {"gold": {"gte": 0}}) and make every way in '
            "guarantee it, or set the var on the way in."
        ),
        "region-too-wide": (
            "The region reads too much on arrival to check from every state: "
            "narrow its 'assume', declare a group for flags that exclude each "
            "other, set scratch state on the way in, or split the region."
        ),
        "region-exit-unreached": (
            "No scene in the region leads to that exit: remove it from the "
            "region's 'exits', or fix its spelling."
        ),
        "region-softlock": (
            "From the arrival state the message names, the region strands the "
            "player at that scene. If play can arrive like that, give the scene "
            "a way out; if it cannot, say why: tighten the region's 'assume' "
            "(every way in must then guarantee it) or declare a group."
        ),
        "region-truncated": (
            "The region's walk ran out of budget, so it is not proven: raise "
            "max_states, or make the region read less on arrival."
        ),
        "unconfirmed-scene": (
            "The checker could not find a route the game accepts to this "
            f"scene{_WITNESS_HOW} If it should not be reachable, remove the "
            "links to it."
        ),
        "unconfirmed-choice": (
            "The checker could not find a route the game accepts to a state "
            f"offering this choice{_WITNESS_HOW}"
        ),
        "unconfirmed-ending": (
            "The checker could not find a route the game accepts to this "
            f"ending{_WITNESS_HOW} Or check the gates on the way."
        ),
        "no-ending-confirmed": (
            f"No ending was confirmed reachable{_WITNESS_HOW} Or check the "
            "gates on the way to the endings."
        ),
        "witness-broken": (
            "The game no longer accepts this recorded route -- usually because "
            "a scene it passes was rewritten (a stub filled with real scenes "
            "takes more choices): call repair_witnesses to re-route every "
            "broken route through the new scenes. If it cannot, play the path "
            "again with play_path (route is the part that still replays) and "
            "save it with save_witness under the same label."
        ),
        "witness-astray": (
            "The route still replays, but ends somewhere other than the scene "
            "its label names -- usually because a scene on its way was "
            "rewritten. Call repair_witnesses to re-route it to its labelled "
            "scene; if it cannot, play there with play_path (to=<the scene>) "
            "and save the route with save_witness under the same label."
        ),
        "contract-extra-outcome": (
            "The region can do something its stub in the skeleton does not "
            "allow: change the region so that outcome cannot happen, or, if the "
            "plan changed, add the outcome to the stub first."
        ),
        "contract-missing-outcome": (
            "The skeleton's stub promises an outcome this region never gives: "
            "write the path that gives it, or, if the plan changed, remove it "
            "from the stub first."
        ),
        "contract-declaration-differs": (
            "The region's exits, reads or assume differ from its stub's: make "
            "them match, or change the stub first if the plan moved."
        ),
        "contract-region-missing": (
            "The skeleton plans a region the story does not declare yet: write "
            "it, with the stub's region declaration on its entry scene."
        ),
        "contract-row-entry": (
            "A contract row is entered at the region whose id is the row's "
            "name: name the row after its first region."
        ),
        "contract-unsummarized": (
            "The region's outcomes could not be listed (see the message): "
            "bound the loop that keeps changing a key, or the var the "
            "message names."
        ),
        "region-missing-exit": (
            f"An exit of the region declared on {where} names no scene: fix "
            "the id in its 'exits', or write that scene."
        ),
        "not-total-undecided": (
            f"Give {where} one choice with no 'if' or 'when', so it can never "
            "strand the player, or declare a region around it."
        ),
    }
    return fixes.get(code, "Read the message; it names what to change.")


def problem(
    severity: str,
    code: str,
    message: str,
    *,
    scene: str | None = None,
    choice: int | None = None,
    goto: str | None = None,
) -> Result:
    """One problem record, with its fix attached."""
    record: Result = {"severity": severity, "code": code}
    if scene is not None:
        record["scene"] = scene
    if choice is not None:
        record["choice"] = choice
    record["message"] = message
    record["fix"] = _fix(code, scene, message, goto)
    return record


def _goto(story: Story | None, scene: str | None, choice: int | None) -> str | None:
    """The target of ``scene``'s ``choice``, when the story is at hand.

    A validator problem that names a choice always names one of a scene that
    exists (a dangling ``goto``), so with the story present the lookup holds.
    """
    if story is None or scene is None or choice is None:
        return None
    return story.scenes[scene].choices[choice].goto


def content_problems(
    problems: Iterable[Problem], story: Story | None = None
) -> list[Result]:
    """Engine :class:`Problem`\\ s as error records.

    ``story`` -- when the content parsed and only the graph is broken -- lets a
    dangling ``goto`` fix name the scene to write.
    """
    records = [
        problem(
            "error",
            p.code,
            p.message,
            scene=p.scene,
            choice=p.choice,
            goto=_goto(story, p.scene, p.choice),
        )
        for p in problems
    ]
    if story is not None:
        existing = ", ".join(sorted(story.art)) or "none yet"
        for record in records:
            if record["code"] == "missing-art":
                record["fix"] += f" Art that exists: {existing}."
    return records


def finding_problems(findings: Sequence[Finding]) -> list[Result]:
    """Analysis findings as problem records, errors first.

    A finding a walk-free proof made carries the ``state`` it was found in (a
    gap, or a region's arrival) and the ``route`` of choice indices that leads
    on from there; both ride along when present.
    """
    ordered = sorted(findings, key=lambda f: f.severity.value != "error")
    records: list[Result] = []
    for f in ordered:
        record = problem(
            f.severity.value, f.code, f.message, scene=f.scene, choice=f.choice
        )
        if f.scenes:
            record["scenes"] = list(f.scenes)
        if f.state:
            record["state"] = dict(f.state)
        # A broken witness's route is as long as the story; the message
        # names it by label, and repair_witnesses needs nothing more.
        if f.route and f.code != "witness-broken":
            record["route"] = list(f.route)
        records.append(record)
    return records


def brief(record: Result) -> str:
    """A problem in a line: ``warning softlock in scene 'x'``, or its message
    when no scene places it (a flag, say)."""
    where = f" in scene '{record['scene']}'" if "scene" in record else None
    return f"{record['severity']} {record['code']}{where or ': ' + record['message']}"


def located_in(record: Result, scenes: Container[str]) -> bool:
    """Whether a problem record concerns one of ``scenes``: the scene it is
    located in, or any of the ``scenes`` a finding about several names."""
    named = record.get("scenes") or [record.get("scene")]
    return any(scene in scenes for scene in named)


def failure(
    error: str,
    *,
    problems: list[Result] | None = None,
    next_steps: list[str] | None = None,
) -> Result:
    """A call that could not do its job."""
    return {
        "ok": False,
        "error": error,
        "problems": problems or [],
        "next_steps": next_steps or [],
    }


def _broken(problems: list[Result]) -> Result:
    """The answer for a story too broken for the tool that was called."""
    return failure(
        "the story has problems that stop this tool; each is listed under "
        "problems with a fix",
        problems=problems,
        next_steps=[
            "Apply each problem's fix (write_scene rewrites a scene), then call "
            "check_story to confirm."
        ],
    )


#: Exceptions a tool turns into ``ok: false`` rather than a protocol error.
#: Content problems carry located records; the rest are environmental (a file
#: that cannot be read, a path no filesystem accepts) and carry a sentence.
_ENVIRONMENTAL = (OSError, ValueError, RecursionError, OverflowError)


def guarded(work: Callable[[], Result]) -> Result:
    """Run ``work``; any failure comes back as an ``ok: false`` answer.

    A malformed story is an ordinary answer for an authoring tool, not a crash,
    so a :class:`ContentError` returns its located problems with fixes. Anything
    environmental returns its message, so the agent is never left reading a
    bare traceback.
    """
    try:
        return work()
    except ArgumentError as err:
        return failure(
            str(err),
            problems=[problem("error", err.code, str(err))],
            next_steps=err.next_steps,
        )
    except StoryProblems as err:
        return _broken(err.problems)
    except ContentError as err:
        return _broken(content_problems(err.problems))
    except _ENVIRONMENTAL as err:
        return failure(f"{type(err).__name__}: {err}")
