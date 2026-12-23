"""The shared answer shape: problem records, fixes, and the failure guard."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import nanorpg
from nanorpg.engine.analysis import DEFAULT_CHECKS, Check, Finding, Severity
from nanorpg.engine.models import ContentError, Problem
from nanorpg_mcp import results


def test_resolve_makes_a_path_absolute() -> None:
    assert results.resolve("some/story").is_absolute()


def test_resolve_refuses_an_empty_path() -> None:
    with pytest.raises(results.StoryPathError, match="path is empty"):
        results.resolve("  ")


@pytest.mark.parametrize(
    ("message", "topic"),
    [
        ("condition var 'g' must be a number", "conditions"),
        ("effect 'flags' must be an object", "effects"),
        ("choice is missing required field 'label'", "choices"),
        ("meta.json 'title' must be a string", "meta"),
        ("addon entry must be a name string or an object", "meta"),
        ("art file x.txt contains a control character", "art"),
        ("scene 'a' is missing required field 'text'", "scenes"),
    ],
)
def test_a_parse_error_points_at_its_reference_topic(message: str, topic: str) -> None:
    assert results.topic_for(message) == topic


def test_a_problem_record_carries_a_fix_and_only_known_locations() -> None:
    record = results.problem("warning", "softlock", "stuck", scene="b")
    assert record == {
        "severity": "warning",
        "code": "softlock",
        "scene": "b",
        "message": "stuck",
        "fix": record["fix"],
    }
    assert "scene 'b'" in record["fix"]


@pytest.mark.parametrize(
    "code",
    [
        "duplicate-scene",
        "missing-start",
        "missing-art",
        "unreachable-scene",
        "no-ending",
        "softlock",
        "dead-choice",
        "ghost-scene",
        "truncation",
        "write-only-flag",
        "read-never-set-flag",
        "write-only-var",
        "unsatisfiable-var-gate",
        "unreferenced-art",
        "unsatisfiable-count",
        "count-out-of-reach",
        "unshowable-locked",
        "prose-reads-unset",
        "unknown-term",
        "unused-term",
    ],
)
def test_every_engine_code_has_its_own_fix(code: str) -> None:
    generic = results.problem("error", "something-new", "m")["fix"]
    fix = results.problem("error", code, "m", scene="s")["fix"]
    assert fix != generic
    assert fix.isascii()


def _engine_codes() -> set[str]:
    """Every problem and finding code the engine source can produce.

    Read from the source, so a new code is covered the day it is written: a
    ``code="..."`` keyword, and any literal shaped like a code of the
    region, contract or witness families (raised through small helpers).
    """
    root = Path(nanorpg.__file__).parent / "engine"
    found: set[str] = set()
    for module in root.rglob("*.py"):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "code":
                value = node.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found.add(value.value)
                if isinstance(value, ast.JoinedStr):
                    found |= {"unconfirmed-scene", "unconfirmed-ending"}
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.fullmatch(
                    r"(region|contract|witness)-[a-z]+(-[a-z]+)*", node.value
                )
            ):
                found.add(node.value)
    return found - {""}


@pytest.mark.parametrize("code", sorted(_engine_codes()))
def test_every_code_in_the_engine_source_has_its_own_fix(code: str) -> None:
    generic = results.problem("error", "something-new", "m")["fix"]
    fix = results.problem("warning", code, "m", scene="s")["fix"]
    assert fix != generic, code
    assert fix.isascii()


def test_the_engine_code_scan_finds_every_family() -> None:
    found = _engine_codes()
    assert {"dangling-goto", "region-softlock", "contract-extra-outcome"} <= found
    assert {"unconfirmed-scene", "unconfirmed-choice", "witness-broken"} <= found


@pytest.mark.parametrize("check", DEFAULT_CHECKS, ids=lambda check: check.name)
def test_every_analysis_check_has_its_own_fix(check: Check) -> None:
    # A new check without a fix would fall back to the generic sentence.
    generic = results.problem("error", "something-new", "m")["fix"]
    assert results.problem("warning", check.name, "m", scene="s")["fix"] != generic


def test_an_unknown_code_still_gets_a_fix() -> None:
    assert "message" in results.problem("error", "custom", "m")["fix"]


def test_a_dangling_goto_fix_names_the_target_only_when_known() -> None:
    [unknown] = results.content_problems(
        [Problem("m", "dangling-goto", scene="gone", choice=0)]
    )
    # No story to look the target up in: the fix still reads as an instruction.
    assert unknown["fix"].startswith("Write the missing scene with write_scene")


def test_findings_become_records_errors_first() -> None:
    records = results.finding_problems(
        [
            Finding(Severity.WARNING, "w", code="softlock", scene="a"),
            Finding(Severity.ERROR, "e", code="no-ending"),
        ]
    )
    assert [r["severity"] for r in records] == ["error", "warning"]


def test_guarded_turns_a_content_error_into_records() -> None:
    def work() -> results.Result:
        raise ContentError("bad", [Problem("bad", scene="a")])

    answer = results.guarded(work)
    assert answer["ok"] is False
    assert answer["problems"][0]["scene"] == "a"
    assert "check_story" in answer["next_steps"][0]


@pytest.mark.parametrize(
    "error",
    [
        PermissionError("denied"),
        ValueError("embedded null"),
        RecursionError("deep"),
        OverflowError("big"),
    ],
)
def test_guarded_turns_environmental_errors_into_answers(error: Exception) -> None:
    def work() -> results.Result:
        raise error

    answer = results.guarded(work)
    assert answer["ok"] is False
    assert answer["error"].startswith(type(error).__name__)


def test_guarded_passes_a_good_answer_through(tmp_path: Path) -> None:
    assert results.guarded(lambda: {"ok": True}) == {"ok": True}
