"""Witness generation: the seeded coverage search behind --witness-out."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from nanorpg.cli import main
from nanorpg.engine.analysis import cover as cover_module
from nanorpg.engine.analysis.cover import cover
from nanorpg.engine.analysis.reach import confirm, replay
from nanorpg.engine.models import Condition, Effect, InitialState, Scene, Story
from nanorpg.engine.state import GameState
from nanorpg.engine.witness import read_witnesses, story_witnesses


def _go(goto: str, **extra: Any) -> dict[str, Any]:
    return {"label": "go", "goto": goto, **extra}


def _if(goto: str, gate: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _go(goto, **{"if": gate}, **extra)


def _story(raw: dict[str, Any], start: str = "a", **initial: Any) -> Story:
    scenes = {sid: Scene.from_dict(sid, body) for sid, body in raw.items()}
    return Story(
        "T", start, scenes, {}, initial=InitialState.from_dict(initial), check="regions"
    )


def _season(**more: Any) -> dict[str, Any]:
    return {"vars": {"season": {"inc": 1}, **more.pop("vars", {})}, **more}


#: Four seasons, then the vault. Its gold needs a player who trained exactly
#: twice, steadied once, bought the key and bears no brand -- every move of the
#: four right, which the archive search finds without any broad play. Its
#: last choice can never be offered (nothing sets 'never').
VAULT: dict[str, Any] = {
    "a": {
        "text": "a",
        "choices": [
            _if("train", {"vars": {"season": {"lt": 4}}}),
            _if("shop", {"vars": {"season": {"lt": 4}}}),
            _if("vault", {"vars": {"season": {"eq": 4}}}),
            _if("lost", {}),
        ],
    },
    "train": {
        "text": "t",
        "choices": [
            _go("a", effect=_season(vars={"skill": {"inc": 1}})),
            _go("a", effect=_season(flags={"brand": True})),
            _go("a", effect=_season(flags={"calm": True})),
        ],
    },
    "shop": {
        "text": "s",
        "choices": [
            _go("a", effect=_season(items={"add": ["key"]})),
            _go(
                "a",
                effect={
                    "items": {"remove": ["key"]},
                    "flags": {"brand": False},
                    "vars": {"season": {"set": 1}, "luck": {"set": 3}},
                },
            ),
        ],
    },
    "vault": {
        "text": "v",
        "choices": [
            _if(
                "gold",
                {
                    "vars": {"skill": {"eq": 2}},
                    "items": ["key"],
                    "none": ["brand"],
                    "any": ["calm", "brand"],
                },
            ),
            _if("end", {"count": {"flags": ["calm"], "items": ["key"], "gte": 2}}),
            _go("end"),
            _if("end", {"all": ["never"]}),
        ],
    },
    "lost": {"text": "l", "choices": [_go("end")]},
    "gold": {"text": "g"},
    "end": {"text": "e"},
}


def test_the_search_finds_what_play_reaches_and_names_the_rest() -> None:
    story = _story(VAULT)
    found = cover(story, plays=0, tries=200)
    assert "gold" in found.scenes and ("vault", 1) in found.choices
    assert found.missing == (("vault", 3),)
    assert found.plays > 0
    for route in found.routes.values():
        assert replay(story, route).blocked is None
    # The routes are the proof the checker wants: only the dead choice is left.
    reach = confirm(story, witnesses=list(found.routes.items()))
    assert set(reach.unconfirmed) == set()
    assert set(reach.dead) == {("vault", 3)}


def test_the_search_is_repeatable() -> None:
    story = _story(VAULT)
    assert (
        cover(story, plays=0, tries=200).routes
        == cover(story, plays=0, tries=200).routes
    )
    assert (
        cover(story, plays=50, tries=0).routes == cover(story, plays=50, tries=0).routes
    )


def test_broad_play_alone_stops_once_a_batch_adds_nothing() -> None:
    # Holding the key from the start, a player weighs giving it up at once.
    story = _story(VAULT, items=["key"])
    found = cover(story, tries=0)
    assert "end" in found.scenes and ("vault", 3) in found.missing
    # One batch confirmed things, the next nothing: two batches, not twenty
    # (and a few plays' worth of beam for what broad play left).
    assert 2 * cover_module._BATCH <= found.plays < 3 * cover_module._BATCH


def test_labels_name_an_ending_once_and_never_reuse_a_witness_label() -> None:
    story = _story(VAULT)
    # Witness labels are free text: 'gold' here names a route through 'lost'.
    given = [("gold", (3,)), ("cover_001", (3, 0))]
    found = cover(story, witnesses=given, plays=0, tries=200)
    assert list(found.routes) == ["cover_002"]
    assert replay(story, found.routes["cover_002"]).scene == "gold"
    # Every target the witnesses already confirm stays confirmed.
    assert {"lost", "end"} <= found.scenes
    # Without them, the route takes its ending's name.
    assert "gold" in cover(story, plays=0, tries=200).routes


def test_routes_already_known_leave_nothing_to_add() -> None:
    story = _story(VAULT)
    first = cover(story, plays=0, tries=200)
    again = cover(story, witnesses=list(first.routes.items()), plays=0, tries=10)
    assert again.routes == {}
    assert again.missing == first.missing


def test_a_budget_stops_the_search_and_says_so() -> None:
    story = _story(VAULT)
    spent = cover(story, plays=10, tries=200, budget=12)
    assert spent.exhausted and spent.plays <= 12 + 1
    assert "gold" in spent.missing
    assert cover(story, plays=0, tries=200, budget=10**6).exhausted is False


def test_a_story_that_never_ends_still_stops() -> None:
    # Two scenes in a loop, and a way out nothing ever opens.
    story = _story(
        {
            "a": {"text": "a", "choices": [_go("b"), _if("c", {"all": ["never"]})]},
            "b": {"text": "b", "choices": [_go("a")]},
            "c": {"text": "c"},
        }
    )
    found = cover(story, plays=3, tries=5)
    assert found.scenes == {"a", "b"}
    # Nearest the start first: the way out of 'a', then the scene past it.
    assert found.missing == (("a", 1), "c")
    # Found by the search alone, 'b' is played on past, round and round.
    alone = cover(story, plays=0, tries=5)
    assert alone.scenes == {"a", "b"}
    assert max(len(route) for route in alone.routes.values()) > 50


def test_check_writes_found_routes_to_the_witness_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    story = tmp_path / "s"
    (story / "scenes").mkdir(parents=True)
    (story / "scenes" / "s.json").write_text(json.dumps(VAULT), "utf-8")
    meta = {"title": "T", "start": "a", "check": "regions"}
    (story / "meta.json").write_text(json.dumps(meta), "utf-8")
    out = story / "witnesses.json"
    out.write_text(
        json.dumps({"nanorpg_witnesses": 1, "routes": {"mine": [3]}}), "utf-8"
    )
    assert main(["--story", str(story), "--check", "--witness-out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "new witness routes to" in printed
    assert "1 scene or choices still unconfirmed" in printed
    labels = [w.label for w in read_witnesses(out)]
    assert labels[0] == "mine" and len(labels) > 1
    # A later check picks the story's own file up unasked: only the dead
    # choice is left.
    assert main(["--story", str(story), "--check"]) == 0
    report = capsys.readouterr().out
    assert "1 dead, 0 unconfirmed" in report


def test_a_bundle_has_no_witness_files_beside_it(tmp_path: Path) -> None:
    bundle = tmp_path / "story.nanostory"
    bundle.write_text("{}", "utf-8")
    assert story_witnesses(bundle) == []


def test_witness_out_repairs_the_routes_already_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tests = Path(__file__).parent
    root = tmp_path / "fair"
    shutil.copytree(tests / "fixtures" / "stories" / "regions", root)
    out = root / "witnesses.json"
    routes = json.loads(out.read_text("utf-8"))
    # A route no repair can save is left as it is (the check reports it).
    routes["routes"]["lost"] = [9]
    out.write_text(json.dumps(routes), "utf-8")
    # Fill in the lists: a win is cheered before the herald calls, one step
    # more, so the knight's recorded route stops replaying.
    scenes_file = root / "scenes" / "fair.json"
    scenes = json.loads(scenes_file.read_text("utf-8"))
    scenes["joust"]["choices"][0]["goto"] = "cheer"
    scenes["cheer"] = {
        "text": "Cheers.",
        "choices": [{"label": "on", "goto": "herald"}],
    }
    scenes_file.write_text(json.dumps(scenes), "utf-8")
    assert main(["--story", str(root), "--check", "--witness-out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "repaired 1 witness route in" in printed and "home_knight" in printed
    assert "witness 'lost' is refused at step 0" in printed
    assert [w.label for w in read_witnesses(out)][:3] == [
        "home_knight",
        "home_squire",
        "lost",
    ]


# --------------------------------------------------------------------------- #
# The beam pass
# --------------------------------------------------------------------------- #


def test_the_beam_finds_what_no_random_search_tried() -> None:
    # No broad play and no archive picks: the beam alone reaches the gold.
    story = _story(VAULT)
    found = cover(story, plays=0, tries=0)
    assert "gold" in found.scenes and ("vault", 0) in found.choices
    assert found.missing == (("vault", 3),)
    assert found.routes == cover(story, plays=0, tries=0).routes
    assert replay(story, found.routes["gold"]).scene == "gold"


def test_a_beam_out_of_budget_or_depth_gives_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search = cover_module._Cover(_story(VAULT), 0)
    search.credit(())
    assert search.beam("gold", budget=0) is False
    monkeypatch.setattr(cover_module, "BEAM_DEPTH", 1)
    assert search.beam("gold") is False
    assert "gold" not in search.scenes


def test_a_budget_spent_by_the_beam_stops_the_search() -> None:
    found = cover(_story(VAULT), plays=0, tries=0, budget=1)
    assert found.exhausted
    assert "gold" in found.missing


def test_a_code_var_near_its_value_is_no_nearer() -> None:
    gate = Condition.from_dict({"vars": {"door": {"eq": 15}}})
    state = GameState("a", vars={"door": 14})
    assert cover_module._closeness(gate, state) > 0
    assert cover_module._closeness(gate, state, frozenset({"door"})) == 0


def test_a_var_only_ever_set_is_a_code() -> None:
    story = _story(
        {
            "a": {
                "text": "a",
                "choices": [
                    _go("b", effect={"vars": {"door": {"set": 3}, "gold": {"set": 1}}}),
                    _go("b", effect={"vars": {"gold": {"inc": 1}}}),
                ],
            },
            "b": {"text": "b"},
        }
    )
    assert cover_module._Cover(story, 0).labels == {"door"}


@pytest.mark.parametrize(
    ("effect", "gate", "key", "helps"),
    [
        ({"flags": {"calm": True}}, {"all": ["calm"]}, ("flag", "calm"), True),
        ({"flags": {"calm": False}}, {"all": ["calm"]}, ("flag", "calm"), False),
        ({"flags": {"brand": False}}, {"none": ["brand"]}, ("flag", "brand"), True),
        ({"items": {"add": ["key"]}}, {"items": ["key"]}, ("item", "key"), True),
        ({"items": {"remove": ["key"]}}, {"items": ["key"]}, ("item", "key"), False),
        ({"vars": {"d": {"set": 15}}}, {"vars": {"d": {"eq": 15}}}, ("var", "d"), True),
        ({"vars": {"d": {"set": 2}}}, {"vars": {"d": {"eq": 15}}}, ("var", "d"), False),
        ({"vars": {"g": {"inc": 1}}}, {"vars": {"g": {"gte": 8}}}, ("var", "g"), True),
        ({"vars": {"g": {"inc": 1}}}, {"vars": {"g": {"lte": 1}}}, ("var", "g"), False),
        ({"vars": {"g": {"inc": -1}}}, {"vars": {"g": {"lt": 1}}}, ("var", "g"), True),
        ({"vars": {"g": {"inc": 1}}}, {"vars": {"g": {"ne": 0}}}, ("var", "g"), True),
        ({"vars": {"h": {"inc": 1}}}, {"vars": {"g": {"gt": 0}}}, ("var", "g"), False),
    ],
)
def test_a_helper_is_a_write_that_moves_a_gate_closer(
    effect: dict[str, Any], gate: dict[str, Any], key: tuple[str, str], helps: bool
) -> None:
    assert (
        cover_module._helps(Effect.from_dict(effect), Condition.from_dict(gate), key)
        is helps
    )


def test_a_beam_that_fails_from_the_start_tries_the_checkpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    story = _story(
        {
            "a": {"text": "a", "choices": [_go("b")]},
            "b": {"text": "b", "choices": [_go("c")]},
            "c": {"text": "c", "choices": [_go("d")]},
            "d": {"text": "d"},
        }
    )
    monkeypatch.setattr(cover_module, "BEAM_DEPTH", 1)
    search = cover_module._Cover(story, 0)
    search.credit((0, 0))  # a route that stood in 'c': a checkpoint
    # One move from the start reaches only 'b'; one from 'c' reaches 'd'.
    assert search.beam("d") is True
    assert "d" in search.scenes
