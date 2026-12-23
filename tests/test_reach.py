"""Witness reachability: slices, replays, verdicts and witness files."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmarks.densegen import generate_dense
from nanorpg.cli import main
from nanorpg.engine.analysis import analyze_story, format_report, walk_states
from nanorpg.engine.analysis import reach as reach_module
from nanorpg.engine.analysis.domains import FLAG, ITEM, ONCE, Key
from nanorpg.engine.analysis.reach import confirm, reach_findings, replay
from nanorpg.engine.analysis.slice import VAR, Slicer, slice_story
from nanorpg.engine.models import (
    Choice,
    Condition,
    CountCheck,
    Effect,
    InitialState,
    Scene,
    Story,
    VarCheck,
    VarOp,
)
from nanorpg.engine.replay import Recording, Step, write_recording
from nanorpg.engine.witness import (
    Witness,
    WitnessError,
    parse_witnesses,
    read_witnesses,
)


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(raw: dict[str, Any], start: str = "a", **initial: Any) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(
        "T", start, scenes, {}, initial=InitialState.from_dict(initial), check="regions"
    )


# --------------------------------------------------------------------------- #
# Slices
# --------------------------------------------------------------------------- #


def test_a_slice_forgets_what_it_does_not_keep() -> None:
    gate = Condition(
        all_flags=("a", "b"),
        any_flags=("a", "c"),
        none_flags=("b", "d"),
        items=("key", "map"),
        var_checks=(VarCheck("x", "gte", 1), VarCheck("y", "lt", 2)),
        count=CountCheck(("a",), ("key",), (("gte", 1),)),
    )
    effect = Effect(
        set_flags=(("a", True), ("b", False)),
        add_items=("key", "map"),
        remove_items=("map",),
        var_ops=(VarOp("x", "inc", 1), VarOp("y", "set", 0)),
    )
    choice = Choice("c", "a", effect=effect, condition=gate, once=True, when=gate)
    story = Story(
        "T",
        "a",
        {"a": Scene("a", "t", (choice,))},
        {},
        initial=InitialState(("a", "b"), ("key",), (("x", 1), ("y", 2))),
    )
    keep: set[Key] = {(FLAG, "a"), (FLAG, "c"), (ITEM, "key"), (VAR, "x")}
    sliced = slice_story(story, keep)
    kept = Condition(
        all_flags=("a",),
        any_flags=("a", "c"),
        items=("key",),
        var_checks=(VarCheck("x", "gte", 1),),
        count=CountCheck(("a",), ("key",), (("gte", 1),)),
    )
    assert sliced.scenes["a"].choices[0] == Choice(
        "c",
        "a",
        effect=Effect(
            set_flags=(("a", True),),
            add_items=("key",),
            var_ops=(VarOp("x", "inc", 1),),
        ),
        condition=kept,
        once=False,
        when=kept,
    )
    assert sliced.initial == InitialState(("a",), ("key",), (("x", 1),))
    # An `any` or `count` naming something untracked goes whole; so does a
    # condition left with nothing, and a once bit that is not kept.
    bare = slice_story(story, {(FLAG, "b"), (ONCE, "a#0")}).scenes["a"].choices[0]
    assert bare.condition == Condition(all_flags=("b",), none_flags=("b",))
    assert bare.once
    assert slice_story(story, set()).scenes["a"].choices[0] == Choice("c", "a")
    # The fast slicer builds the same story.
    for kept_keys in (keep, set(), {(ONCE, "a#0")}):
        assert Slicer(story).slice(kept_keys) == slice_story(story, kept_keys)


@pytest.mark.parametrize("seed", range(60))
def test_a_slice_over_approximates_play(seed: int) -> None:
    # 10.2: whatever play reaches and offers, every slice reaches and offers.
    story = generate_dense(seed, when=seed % 2 == 0)
    whole = walk_states(story, max_states=60_000)
    if whole.truncated:
        return
    rng = random.Random(seed)
    keys: list[Key] = sorted(Slicer(story).touching)
    keep = rng.sample(keys, rng.randint(0, len(keys)))
    sliced = walk_states(slice_story(story, keep), max_states=200_000)
    if sliced.truncated:
        return
    assert whole.reachable <= sliced.reachable
    assert whole.selectable <= sliced.selectable


# --------------------------------------------------------------------------- #
# Replays and verdicts
# --------------------------------------------------------------------------- #

#: The shortest route to `prize` goes through a door the key must open; the
#: key is behind a detour. A slice that forgets the key finds the short route,
#: the engine refuses it, and the search refines.
KEYED = {
    "a": {
        "text": "t",
        "choices": [_if("prize", {"items": ["key"]}), _go("shed"), _go("end")],
    },
    "shed": {"text": "s", "choices": [_go("a", effect={"items": {"add": ["key"]}})]},
    "prize": {"text": "p", "choices": [_go("end")]},
    "end": {"text": "e"},
}


def test_replay_follows_the_engine() -> None:
    story = _story(KEYED)
    blocked = replay(story, [0])
    assert blocked.blocked == (0, "a", 0)
    assert blocked.visited == {"a"}
    walked = replay(story, [1, 0, 0, 0])
    assert walked.blocked is None
    assert (walked.scene, walked.ended) == ("end", True)
    assert walked.visited == {"a", "shed", "prize", "end"}


def test_a_blocked_route_refines_the_search() -> None:
    reach = confirm(_story(KEYED))
    assert reach.scenes == {"a", "shed", "prize", "end"}
    assert reach.endings == {"end": (2,)}
    assert reach.dead == {} and reach.unconfirmed == {}


def test_a_gate_nothing_opens_is_proved_dead() -> None:
    # W3: the slice's short route is refused; only a replay may confirm.
    raw = {
        "a": {"text": "t", "choices": [_if("vault", {"all": ["never"]}), _go("end")]},
        "vault": {"text": "v", "choices": [_go("end")]},
        "end": {"text": "e"},
    }
    reach = confirm(_story(raw))
    assert reach.dead == {
        "vault": frozenset({(FLAG, "never")}),
        ("a", 0): frozenset({(FLAG, "never")}),
        ("vault", 0): frozenset({(FLAG, "never")}),
    }
    assert "vault" not in reach.scenes
    [ghost] = [f for f in reach_findings(_story(raw), reach) if f.code == "ghost-scene"]
    assert ghost.message == (
        "scene 'vault' is linked in the graph but never reached in play -- even "
        "tracking only 1 key (flag never), no route leads there"
    )


def test_an_any_with_an_untracked_name_is_forgotten_whole() -> None:
    # W1: tracking `a` but not `b`, `any: [a, b]` must be forgotten whole, not
    # read as "a is set" -- or `end2`, reached with `b` set and `a` unset,
    # would be "proved" dead.
    raw = {
        "a": {
            "text": "t",
            "choices": [
                _go("mid", effect={"flags": {"b": True}}),
                _go("mid", effect={"flags": {"a": True}}),
            ],
        },
        "mid": {"text": "m", "choices": [_if("t", {"any": ["a", "b"]}), _go("end")]},
        "t": {
            "text": "t",
            "choices": [
                _if("end2", {"none": ["a"], "all": ["c"]}),
                _go("t", effect={"flags": {"c": True}}),
            ],
        },
        "end": {"text": "e"},
        "end2": {"text": "e"},
    }
    reach = confirm(_story(raw))
    assert set(reach.endings) == {"end", "end2"}
    assert ("t", 0) in reach.choices
    assert reach.dead == {}


def test_a_truncated_search_is_unconfirmed_never_dead() -> None:
    # W4: a budget too small to finish a slice walk proves nothing by absence.
    reach = confirm(_story(KEYED), max_states=2)
    assert reach.dead == {}
    assert reach.truncated
    assert "end" in reach.unconfirmed
    assert reach.unconfirmed["end"].endswith("ran out of budget")


def test_an_unconfirmed_target_is_named_honestly() -> None:
    story = _story(KEYED)
    reach = confirm(story, max_states=2)
    codes = {f.code for f in reach_findings(story, reach)}
    assert {"unconfirmed-ending", "unconfirmed-scene", "no-ending-confirmed"} <= codes
    message = next(
        f.message
        for f in reach_findings(story, reach)
        if f.code == "unconfirmed-ending"
    )
    assert message == (
        "could not confirm that ending 'end' can ever be reached: the search "
        "tracking no state at all ran out of budget. If it is reachable, keep "
        "a route to it in the story's witness file (witnesses.json)."
    )


def test_a_choice_left_unconfirmed_is_reported() -> None:
    story = _story(KEYED)
    reach = confirm(story)
    reach.unconfirmed[("a", 1)] = "test"
    reach.choices.discard(("a", 1))
    [finding] = [
        f for f in reach_findings(story, reach) if f.code == "unconfirmed-choice"
    ]
    assert finding.message.startswith("could not confirm that 'a' choice 1 ('go')")


def test_rounds_run_out_honestly() -> None:
    # A gauntlet of fourteen gates, each opened by its own detour: the key set
    # grows one gate per round, and twelve rounds are not enough.
    names = [f"k{i}" for i in range(14)]
    detours = [_go(f"d{i}") for i in range(14)]
    raw: dict[str, Any] = {"a": {"text": "t", "choices": [_go("g0"), *detours]}}
    for i, name in enumerate(names):
        nxt = f"g{i + 1}" if i + 1 < len(names) else "goal"
        raw[f"g{i}"] = {"text": "g", "choices": [_if(nxt, {"all": [name]}), _go("a")]}
        raw[f"d{i}"] = {
            "text": "d",
            "choices": [_go("a", effect={"flags": {name: True}})],
        }
    raw["goal"] = {"text": "the end"}
    story = _story(raw)
    reach = confirm(story)
    assert "goal" not in reach.dead
    why = reach.unconfirmed["goal"]
    assert why.startswith("a route tracking 12 keys (")
    assert why.endswith("which play did not offer")
    # A witness settles it.
    route = [i + 1 for i in range(14)]
    walk = [0 for _ in range(14)]
    witnessed = confirm(story, witnesses=[("all keys", _gauntlet(route, walk))])
    assert "goal" in witnessed.endings


def _gauntlet(detours: list[int], gates: list[int]) -> list[int]:
    """Take every detour from the hub (each returns there), then every gate."""
    return [step for d in detours for step in (d, 0)] + [0, *gates]


def test_no_ending_is_an_error_when_every_ending_is_dead() -> None:
    raw = {
        "a": {"text": "t", "choices": [_go("a"), _if("end", {"all": ["never"]})]},
        "end": {"text": "e"},
    }
    story = _story(raw)
    codes = [f.code for f in reach_findings(story, confirm(story))]
    assert "no-ending" in codes


def test_the_report_carries_confirmed_endings_and_routes() -> None:
    report = analyze_story(_story(KEYED))
    assert report.endings == {"end"}
    assert report.routes == {"end": (2,)}
    assert report.reachable_scenes == {"a", "shed", "prize", "end"}
    assert "reachability: 4/4 scenes and 5/5 choices confirmed" in format_report(report)
    assert report.findings == ()


@pytest.mark.parametrize("seed", range(80))
def test_verdicts_agree_with_the_whole_walk(seed: int) -> None:
    story = replace(generate_dense(seed, when=seed % 2 == 1), check="regions")
    whole = walk_states(story, max_states=60_000)
    if whole.truncated:
        return
    reach = confirm(story, max_states=60_000)
    assert reach.scenes <= whole.reachable
    assert reach.choices <= whole.selectable
    for target in reach.dead:
        if isinstance(target, str):
            assert target not in whole.reachable
        else:
            assert target not in whole.selectable
    # Nothing is lost: what play reaches is confirmed or (honestly) open.
    for scene in whole.reachable:
        assert scene in reach.scenes or scene in reach.unconfirmed
    for ending, route in reach.endings.items():
        assert replay(story, route).scene == ending


# --------------------------------------------------------------------------- #
# Witness files
# --------------------------------------------------------------------------- #


def test_witnesses_are_replayed_first() -> None:
    story = _story(KEYED)
    reach = confirm(story, witnesses=[("long way", [1, 0, 0, 0]), ("bad", [0])])
    assert reach.endings["end"] in ((2,), (1, 0, 0, 0))
    assert reach.broken == [("bad", (0, "a", 0))]
    # The shortest witnessed route to an ending is the one kept.
    kept = confirm(story, witnesses=[("short", [2]), ("long", [1, 0, 0, 0])])
    assert kept.endings["end"] == (2,)
    [broken] = [f for f in reach_findings(story, reach) if f.code == "witness-broken"]
    assert broken.message == (
        "witness 'bad' is refused at step 0: 'a' choice 0 is not offered there. "
        "Re-record it, or fix the route."
    )


def test_a_witness_file_parses() -> None:
    data = {"nanorpg_witnesses": 1, "routes": {"end_a": [0, 2], "end_b": []}}
    assert parse_witnesses(data) == [Witness("end_a", (0, 2)), Witness("end_b", ())]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "must be an object"),
        ({"nanorpg_witnesses": 2, "routes": {}}, "unsupported witness file version"),
        ({"nanorpg_witnesses": 1, "route": {}}, "unknown field"),
        ({"nanorpg_witnesses": 1, "routes": []}, "'routes' must be an object"),
        ({"nanorpg_witnesses": 1, "routes": {"x": 3}}, "must be a list"),
        ({"nanorpg_witnesses": 1, "routes": {"x": [-1]}}, "choice indices"),
        ({"nanorpg_witnesses": 1, "routes": {"x": [True]}}, "choice indices"),
        ({"nanorpg_witnesses": 1, "routes": {"x": [1.5]}}, "choice indices"),
        ({"nanorpg_witnesses": 1, "routes": {"\x07": []}}, "control character"),
    ],
)
def test_a_bad_witness_file_is_refused(data: Any, message: str) -> None:
    with pytest.raises(WitnessError, match=message):
        parse_witnesses(data)


def test_witnesses_are_read_from_files_recordings_and_directories(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "w"
    folder.mkdir()
    (folder / "a.json").write_text(
        json.dumps({"nanorpg_witnesses": 1, "routes": {"short": [2]}}), "utf-8"
    )
    write_recording(
        Recording("a", "end", (Step("a", 1), Step("shed", 0), Step("a", 2))),
        folder / "long.nanopath",
    )
    (folder / "notes.txt").write_text("ignored", "utf-8")
    assert read_witnesses(folder) == [
        Witness("short", (2,)),
        Witness("long", (1, 0, 2)),
    ]
    assert read_witnesses(folder / "a.json") == [Witness("short", (2,))]
    with pytest.raises(WitnessError, match="no witness file"):
        read_witnesses(tmp_path / "missing.json")
    with pytest.raises(WitnessError, match="no recording"):
        read_witnesses(tmp_path / "missing.nanopath")
    (tmp_path / "bad.json").write_text("{", "utf-8")
    with pytest.raises(WitnessError, match="invalid JSON"):
        read_witnesses(tmp_path / "bad.json")
    (tmp_path / "bin.json").write_bytes(b"\xff\xfe")
    with pytest.raises(WitnessError, match="could not read"):
        read_witnesses(tmp_path / "bin.json")


def test_check_takes_witnesses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    story = tmp_path / "s"
    (story / "scenes").mkdir(parents=True)
    (story / "scenes" / "s.json").write_text(json.dumps(KEYED), "utf-8")
    meta = {"title": "T", "start": "a", "check": "regions"}
    (story / "meta.json").write_text(json.dumps(meta), "utf-8")
    witness = tmp_path / "w.json"
    witness.write_text(
        json.dumps({"nanorpg_witnesses": 1, "routes": {"bad": [0]}}), "utf-8"
    )
    assert main(["--story", str(story), "--check", "--witness", str(witness)]) == 0
    assert "warning: witness 'bad' is refused at step 0" in capsys.readouterr().out
    witness.write_text("[]", "utf-8")
    assert main(["--story", str(story), "--check", "--witness", str(witness)]) == 2
    assert "cannot read witnesses" in capsys.readouterr().err


def test_a_search_budget_leaves_the_rest_unconfirmed_and_says_so() -> None:
    # An interactive check must answer: past the budget, nothing more is tried.
    story = _story(KEYED)
    reach = confirm(story, budget=1)
    assert reach.exhausted and reach.truncated
    spent = [why for why in reach.unconfirmed.values() if "budget of 1" in why]
    assert spent
    assert spent[0] == "the search's budget of 1 states was spent before it was tried"
    assert not confirm(story, budget=10**6).exhausted
    # Each walk is capped by what is left, so the total stays near the budget
    # (a walk may finish expanding the state it stops at).
    assert confirm(story, budget=5).states <= 5 + len(KEYED["a"]["choices"])


def test_a_narrowed_search_gives_verdicts_to_those_scenes_only() -> None:
    story = _story(KEYED)
    reach = confirm(story, only={"end"})
    assert reach.linked == {"end"} and reach.pairs == frozenset()
    assert reach.scope == {"end"}
    # An ending outside the scope is no error: the narrowed run never looked.
    narrowed = confirm(story, only={"a"}, max_states=2)
    codes = {f.code for f in reach_findings(story, narrowed)}
    assert "no-ending-confirmed" not in codes


# --------------------------------------------------------------------------- #
# Checkpoints (design 6.5)
# --------------------------------------------------------------------------- #


def _long_road(n: int) -> dict[str, Any]:
    """A road of ``n`` scenes, a camp at its end, and a gated prize past it.

    The camp loops on a counter, so a replay stands in it in several states.
    """
    raw: dict[str, Any] = {
        f"r{k}": {"text": "r", "choices": [_go(f"r{k + 1}")]} for k in range(n)
    }
    raw[f"r{n}"] = {"text": "camp", "choices": [_go("camp")]}
    raw["camp"] = {
        "text": "c",
        "choices": [
            _if(
                "camp",
                {"vars": {"rest": {"lt": 6}}},
                effect={"vars": {"rest": {"inc": 1}}},
            ),
            _go("camp"),
            _go("well", effect={"flags": {"drank": True}}),
            _if("prize", {"all": ["drank"]}),
            _go("end"),
        ],
    }
    raw["well"] = {"text": "w", "choices": [_go("camp")]}
    raw["prize"] = {"text": "p", "choices": [_go("end")]}
    raw["end"] = {"text": "e"}
    return raw


def test_a_target_near_a_checkpoint_is_walked_to_from_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    story = _story(_long_road(30), start="r0")
    road = [0] * 31
    # The witness rests at camp six times (six states there, four kept) and
    # once more without resting (the same state again, not kept twice).
    witness = [*road, 0, 0, 0, 0, 0, 0, 1, 4]
    found: list[Any] = []
    real = reach_module._Search.local

    def spy(self: Any, keys: Any, target: Any) -> Any:
        route = real(self, keys, target)
        found.append((target, route))
        return route

    monkeypatch.setattr(reach_module._Search, "local", spy)
    reach = confirm(story, witnesses=[("rest", witness)])
    assert reach.unconfirmed == {} and reach.dead == {}
    # The prize was found by a walk from a camp checkpoint, its route the
    # witness's way to camp plus the steps from there.
    walked = dict(found)
    assert walked["prize"] is not None and walked["prize"][:31] == tuple(road)
    assert replay(story, walked["prize"]).scene == "prize"


def test_a_corridor_slice_keeps_its_scenes_and_leads_the_rest_out() -> None:
    story = _story(
        {
            "a": {"text": "a", "choices": [_go("b"), _go("~outside~")]},
            "b": {"text": "b", "choices": [_go("c"), _go("a")]},
            "c": {"text": "c"},
            "~outside~": {"text": "o"},
        }
    )
    cut = Slicer(story).slice((), within=frozenset({"b", "c"}), start="b")
    assert cut.start == "b"
    assert set(cut.scenes) == {"b", "c", "~outside~~"}
    assert [c.goto for c in cut.scenes["b"].choices] == ["c", "~outside~~"]


def test_a_witness_that_ends_elsewhere_than_its_label_is_a_warning() -> None:
    story = _story(KEYED)
    # 'end' replays to the end; 'prize' claims the prize but stops at the end;
    # 'cover' names no scene, so it claims nothing.
    witnesses = [("end", (2,)), ("prize", (2,)), ("cover", (2,))]
    reach = confirm(story, witnesses=witnesses)
    assert reach.astray == [("prize", "end")]
    [warning] = [f for f in reach_findings(story, reach) if f.code == "witness-astray"]
    assert warning.message.startswith(
        "witness 'prize' replays, but to 'end', not to the scene its label names"
    )
