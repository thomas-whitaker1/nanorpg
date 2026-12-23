"""The author lint: state written and never read, gates that cannot open.

The sibling of test_analysis.py. Where those checks interpret the state-space
walk, these are static reads of the `Story`, so they are asserted here against
the smallest fixture that can carry the mistake -- and, at the end, against a
walk that stopped early, which is the property that distinguishes them from the
structural family.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from nanorpg.engine.analysis import (
    STATIC_CHECKS,
    Finding,
    Severity,
    StaticCheck,
    analyze_story,
    lint_story,
)
from nanorpg.engine.models import (
    AddonSpec,
    Choice,
    Condition,
    Effect,
    Scene,
    Story,
    VarCheck,
    VarOp,
)


def _story(
    scenes: dict[str, Scene],
    *,
    art: Mapping[str, str] | None = None,
    addons: Sequence[AddonSpec] = (),
) -> Story:
    return Story(
        title="T",
        start="a",
        scenes=scenes,
        art={} if art is None else art,
        addons=tuple(addons),
    )


def _warnings(story: Story) -> list[str]:
    return analyze_story(story).warnings


def _status(**options: object) -> AddonSpec:
    """The status HUD as a story declares it in meta.json."""
    return AddonSpec("status", options)


# --------------------------------------------------------------------------- #
# Flags
# --------------------------------------------------------------------------- #


def test_flag_set_but_never_read_is_warned() -> None:
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (Choice("go", "end", effect=Effect(set_flags=(("seen", True),))),),
            ),
            "end": Scene("end", "END"),
        }
    )
    assert any(
        "flag 'seen' is set by an effect" in w and "changes nothing" in w
        for w in _warnings(story)
    )


def test_flag_the_status_bar_shows_is_not_write_only() -> None:
    # Shown to the player, it is observed -- by them rather than a condition.
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (Choice("go", "end", effect=Effect(set_flags=(("seen", True),))),),
            ),
            "end": Scene("end", "END"),
        },
        addons=[_status(flags={"seen": "you were seen"})],
    )
    assert not any("'seen'" in w for w in _warnings(story))


def test_flag_a_condition_reads_is_not_write_only() -> None:
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (Choice("go", "b", effect=Effect(set_flags=(("seen", True),))),),
            ),
            "b": Scene(
                "b",
                "B",
                (
                    Choice("on", "end", condition=Condition(all_flags=("seen",))),
                    Choice("or", "end"),
                ),
            ),
            "end": Scene("end", "END"),
        }
    )
    assert not any("'seen'" in w for w in _warnings(story))


def test_flag_read_but_never_set_is_warned() -> None:
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("barred", "end", condition=Condition(all_flags=("wsh",))),
                    Choice("open", "end"),
                ),
            ),
            "end": Scene("end", "END"),
        }
    )
    assert any(
        "flag 'wsh' is named by a condition" in w and "renamed flag" in w
        for w in _warnings(story)
    )


# --------------------------------------------------------------------------- #
# Vars and items, and the addons that redeem them
# --------------------------------------------------------------------------- #


def _scores_a_var() -> dict[str, Scene]:
    return {
        "a": Scene(
            "a",
            "A",
            (Choice("go", "end", effect=Effect(var_ops=(VarOp("score", "inc", 1),))),),
        ),
        "end": Scene("end", "END"),
    }


def test_var_written_but_never_read_is_warned() -> None:
    assert any(
        "var 'score' is written by an effect" in w and "never observed" in w
        for w in _warnings(_story(_scores_a_var()))
    )


def test_var_a_declared_status_bar_displays_is_not_write_only() -> None:
    # The false positive the lint exists to avoid: 'score' is read, by the HUD
    # rather than by any condition, so declaring the addon must silence it.
    story = _story(_scores_a_var(), addons=[_status(vars=["score"])])
    assert not any("'score'" in w for w in _warnings(story))


def _grants_an_item() -> dict[str, Scene]:
    return {
        "a": Scene(
            "a",
            "A",
            (Choice("take", "end", effect=Effect(add_items=("lamp",))),),
        ),
        "end": Scene("end", "END"),
    }


def test_no_item_is_write_only_since_the_inventory_command_shows_it() -> None:
    # The default `inventory` command lists every item held, so an item
    # no condition requires is still observed -- with or without a status bar
    # showing the inventory.
    assert not any("'lamp'" in w for w in _warnings(_story(_grants_an_item())))
    story = _story(_grants_an_item(), addons=[_status(items=True)])
    assert not any("'lamp'" in w for w in _warnings(story))


# --------------------------------------------------------------------------- #
# Var gates
# --------------------------------------------------------------------------- #


def _gated_on(check: VarCheck, *, writes: bool) -> Story:
    effect = Effect(var_ops=(VarOp(check.name, "inc", 1),)) if writes else None
    return _story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("gated", "end", condition=Condition(var_checks=(check,))),
                    Choice("open", "end", effect=effect),
                ),
            ),
            "end": Scene("end", "END"),
        }
    )


def test_gate_on_a_var_nothing_writes_cannot_open() -> None:
    story = _gated_on(VarCheck("coin", "gte", 3), writes=False)
    assert any(
        "choice 0 gates on var 'coin' gte 3" in w and "can never open" in w
        for w in _warnings(story)
    )


def test_lint_findings_carry_their_check_name_and_location() -> None:
    story = _gated_on(VarCheck("coin", "gte", 3), writes=False)
    (finding,) = lint_story(story)
    assert (finding.code, finding.scene, finding.choice) == (
        "unsatisfiable-var-gate",
        "a",
        0,
    )


def test_gate_that_already_holds_at_zero_is_not_warned() -> None:
    # Nothing writes 'coin' either, but `lte 0` passes against the default 0,
    # so the gate is permanently open rather than permanently shut.
    story = _gated_on(VarCheck("coin", "lte", 0), writes=False)
    assert not any("can never open" in w for w in _warnings(story))


def test_gate_on_a_var_some_effect_writes_is_not_warned() -> None:
    story = _gated_on(VarCheck("coin", "gte", 1), writes=True)
    assert not any("can never open" in w for w in _warnings(story))


# --------------------------------------------------------------------------- #
# Art
# --------------------------------------------------------------------------- #


def test_art_no_scene_names_is_warned() -> None:
    story = _story(
        {
            "a": Scene("a", "A", (Choice("go", "end"),), art="shown"),
            "end": Scene("end", "END"),
        },
        art={"shown": "|", "orphan": "|"},
    )
    warnings = _warnings(story)
    assert any("art 'orphan' is loaded" in w for w in warnings)
    assert not any("'shown'" in w for w in warnings)


# --------------------------------------------------------------------------- #
# The property that separates the lint from the structural checks
# --------------------------------------------------------------------------- #


def test_lint_still_reports_when_the_walk_is_truncated() -> None:
    # The structural absence-checks fall silent on an incomplete walk. The lint
    # never walks at all, so a budget too small to finish must not hide it.
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice(
                        "count",
                        "a",
                        effect=Effect(var_ops=(VarOp("n", "inc", 1),)),
                        condition=Condition(var_checks=(VarCheck("n", "lt", 1000),)),
                    ),
                    Choice(
                        "stop",
                        "end",
                        effect=Effect(set_flags=(("seen", True),)),
                    ),
                ),
            ),
            "end": Scene("end", "END"),
        }
    )
    report = analyze_story(story, max_states=10)
    assert report.truncated
    assert any("flag 'seen' is set by an effect" in w for w in report.warnings)


# --------------------------------------------------------------------------- #
# lint_story: the same checks, without paying for a walk
# --------------------------------------------------------------------------- #


def test_lint_story_finds_what_the_full_analysis_finds() -> None:
    story = _story(_scores_a_var())
    messages = [f.message for f in lint_story(story)]
    assert any("var 'score' is written by an effect" in m for m in messages)
    # Every static check is a warning; an error would mean a story is
    # unfinishable, which is a question only the walk can answer.
    assert all(f.severity is Severity.WARNING for f in lint_story(story))


def test_lint_story_reports_a_story_no_walk_could_finish() -> None:
    # A scene that only loops has no ending, so analyze_story would spend its
    # whole budget and truncate. The lint answers instantly regardless.
    story = _story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice(
                        "count",
                        "a",
                        effect=Effect(var_ops=(VarOp("n", "inc", 1),)),
                    ),
                ),
            )
        }
    )
    findings = lint_story(story)
    assert any("var 'n' is written by an effect" in f.message for f in findings)


def test_lint_story_takes_a_custom_static_check() -> None:
    def titles_shout(story: Story) -> list[Finding]:
        return [Finding(Severity.WARNING, f"title {story.title!r} is quiet")]

    story = _story({"a": Scene("a", "A")})
    check = StaticCheck("shouty-title", titles_shout)
    findings = lint_story(story, checks=[*STATIC_CHECKS, check])
    assert any("title 'T' is quiet" in f.message for f in findings)


def test_a_static_check_adapted_for_a_walk_reports_identically() -> None:
    # DEFAULT_CHECKS is STATIC_CHECKS adapted through as_check(), so --check and
    # --validate cannot disagree about the story-only half.
    story = _story(_scores_a_var())
    lint = lint_story(story)
    assert lint  # the fixture does carry a lint mistake, or this proves nothing
    walked = analyze_story(story).findings
    assert all(finding in walked for finding in lint)
