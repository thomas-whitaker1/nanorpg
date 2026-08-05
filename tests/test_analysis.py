"""State-aware structural analysis: endings, soft-locks, dead choices, ghosts."""

from __future__ import annotations

from nanorpg.engine.analysis import (
    DEFAULT_CHECKS,
    Check,
    Finding,
    Severity,
    WalkResult,
    analyze_story,
    format_findings,
    format_report,
)
from nanorpg.engine.analysis.walk import _var_abstraction
from nanorpg.engine.models import (
    Choice,
    Condition,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)


def make_story(scenes: dict[str, Scene], *, start: str = "a") -> Story:
    return Story(title="T", start=start, scenes=scenes, art={})


def _needs_flag(flag: str) -> Condition:
    return Condition(all_flags=(flag,))


def test_clean_story_has_no_findings() -> None:
    # A diamond (a->b, a->c, b->d, c->d) so the reachability walk queues 'd'
    # twice, and 'd' is the single ending.
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("b", "b"), Choice("c", "c"))),
            "b": Scene("b", "B", (Choice("d", "d"),)),
            "c": Scene("c", "C", (Choice("d", "d"),)),
            "d": Scene("d", "D"),
        }
    )
    report = analyze_story(story)
    assert report.ok
    assert report.errors == []
    assert report.warnings == []
    assert report.endings == frozenset({"d"})
    assert report.reachable_scenes == frozenset({"a", "b", "c", "d"})
    text = format_report(report)
    assert "endings: d" in text
    assert "no structural problems found." in text


def test_no_reachable_ending_is_an_error() -> None:
    story = make_story({"a": Scene("a", "A", (Choice("loop", "a"),))})
    report = analyze_story(story)
    assert not report.ok
    assert any("reaches an ending" in e for e in report.errors)
    assert "ERROR" in format_report(report)


def test_softlock_is_warned() -> None:
    # 'b' has an authored choice, but it is gated by a flag never set, so the
    # player arrives and cannot move.
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("to b", "b"),)),
            "b": Scene("b", "B", (Choice("locked", "a", condition=_needs_flag("x")),)),
        }
    )
    report = analyze_story(story)
    assert any("'b'" in w and "stranded" in w for w in report.warnings)
    assert report.endings == frozenset()
    text = format_report(report)
    assert "endings reached: 0" in text
    assert "endings:" not in text  # no ending list when none were reached


def test_dead_choice_is_warned() -> None:
    # Choice 1 of 'a' is gated by a flag never set; both choices target 'b', so
    # 'b' stays reachable and there is no ghost -- only a dead choice.
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("open", "b"),
                    Choice("barred", "b", condition=_needs_flag("x")),
                ),
            ),
            "b": Scene("b", "B"),
        }
    )
    report = analyze_story(story)
    assert any(
        "'a' choice 1" in w and "barred" in w and "can never be selected" in w
        for w in report.warnings
    )


def test_ghost_scene_is_warned() -> None:
    # 'c' is linked only from a permanently-gated choice, so it is reachable in
    # the graph but never in play.
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("open", "b"),
                    Choice("barred", "c", condition=_needs_flag("x")),
                ),
            ),
            "b": Scene("b", "B"),
            "c": Scene("c", "C"),
        }
    )
    report = analyze_story(story)
    assert "c" not in report.reachable_scenes
    assert any("'c'" in w and "never reached in play" in w for w in report.warnings)


def test_irrelevant_var_in_loop_does_not_explode() -> None:
    # 'spin' increments a var no condition reads; dropped from the key, the loop
    # collapses to a single state instead of running forever.
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice(
                        "spin",
                        "a",
                        effect=Effect(var_ops=(VarOp("junk", "inc", 1),)),
                    ),
                    Choice("leave", "end"),
                ),
            ),
            "end": Scene("end", "END"),
        }
    )
    report = analyze_story(story)
    assert not report.truncated
    assert report.endings == frozenset({"end"})
    assert report.states_explored <= 3


def test_monotone_relevant_var_is_saturated() -> None:
    # 'v' only ever rises and is compared to a single threshold, so it saturates
    # and the counting loop terminates without truncating.
    leave = Choice(
        "leave", "end", condition=Condition(var_checks=(VarCheck("v", "gte", 1),))
    )
    rise = Choice("rise", "a", effect=Effect(var_ops=(VarOp("v", "inc", 1),)))
    story = make_story(
        {
            "a": Scene("a", "A", (rise, leave)),
            "end": Scene("end", "END"),
        }
    )
    report = analyze_story(story)
    assert not report.truncated
    assert report.ok
    assert report.endings == frozenset({"end"})


def test_truncation_marks_results_incomplete() -> None:
    # A var with a high threshold never saturates within a tiny budget.
    count = Choice(
        "count",
        "a",
        effect=Effect(var_ops=(VarOp("n", "inc", 1),)),
        condition=Condition(var_checks=(VarCheck("n", "lt", 1000),)),
    )
    story = make_story(
        {
            "a": Scene("a", "A", (count, Choice("stop", "end"))),
            "end": Scene("end", "END"),
        }
    )
    report = analyze_story(story, max_states=10)
    assert report.truncated
    assert report.ok  # truncation suppresses the no-ending error
    assert any("incomplete" in w for w in report.warnings)
    assert "warning: analysis stopped" in format_report(report)


def test_var_abstraction_classifies_vars() -> None:
    # 'm' only increases (monotone -> gets a ceiling); 'd' has a decrease and 's'
    # is assigned (both non-monotone -> no ceiling). 'u' is read but the unread
    # scene has a choice with neither condition nor effect, exercising those
    # None branches.
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("plain", "b"),
                    Choice(
                        "rise",
                        "b",
                        effect=Effect(var_ops=(VarOp("m", "inc", 1),)),
                        condition=Condition(var_checks=(VarCheck("m", "gte", 2),)),
                    ),
                    Choice(
                        "drop",
                        "b",
                        effect=Effect(var_ops=(VarOp("d", "inc", -1),)),
                        condition=Condition(var_checks=(VarCheck("d", "gt", 0),)),
                    ),
                    Choice(
                        "assign",
                        "b",
                        effect=Effect(var_ops=(VarOp("s", "set", 5),)),
                        condition=Condition(var_checks=(VarCheck("s", "eq", 5),)),
                    ),
                ),
            ),
            "b": Scene("b", "B"),
        }
    )
    abstraction = _var_abstraction(story)
    assert abstraction.relevant == frozenset({"m", "d", "s"})
    assert "m" in abstraction.ceiling
    assert "d" not in abstraction.ceiling
    assert "s" not in abstraction.ceiling
    assert abstraction.ceiling["m"] == 3  # max threshold (2) + 1


def test_custom_check_is_composed_in_over_the_shared_walk() -> None:
    # A custom check reads the same WalkResult and contributes its own finding,
    # without touching the walk or the report.
    def lonely_scenes(story: Story, walk: WalkResult) -> list[Finding]:
        return [
            Finding(Severity.WARNING, f"scene {scene_id!r} is a lone room")
            for scene_id in sorted(walk.reachable)
            if not story.scenes[scene_id].choices
        ]

    story = make_story(
        {
            "a": Scene("a", "A", (Choice("to end", "end"),)),
            "end": Scene("end", "END"),
        }
    )
    check = Check("lonely", lonely_scenes)
    report = analyze_story(story, checks=[*DEFAULT_CHECKS, check])
    assert any("'end' is a lone room" in w for w in report.warnings)
    assert report.ok  # the added check is a warning, not an error


def test_format_findings_is_empty_when_there_is_nothing_to_say() -> None:
    # The empty string is what lets a caller (--validate) print nothing at all
    # rather than an empty block or a "nothing found" line it did not ask for.
    assert format_findings(()) == ""


def test_format_findings_leads_with_errors() -> None:
    text = format_findings(
        (
            Finding(Severity.WARNING, "second"),
            Finding(Severity.ERROR, "first"),
        )
    )
    assert text == "  ERROR: first\n  warning: second"
