"""Renderer tests: plain vs. color output, wrapping, endings, color detection."""

from __future__ import annotations

import io

import pytest

from nanorpg.engine.models import Choice, Scene
from nanorpg.engine.renderer import Renderer, should_colorize


def render(scene: Scene, **kwargs: object) -> str:
    buf = io.StringIO()
    color = bool(kwargs.get("color", False))
    width = int(kwargs.get("width", 70))
    renderer = Renderer(buf, color=color, clear=False, width=width)
    choices = list(enumerate(scene.choices))
    renderer.render_scene(
        "Title",
        scene,
        kwargs.get("art"),  # type: ignore[arg-type]
        choices,
        command_hint=str(kwargs.get("command_hint", "")),
    )
    return buf.getvalue()


def test_menu_lists_numbered_options_and_hint() -> None:
    buf = io.StringIO()
    Renderer(buf, color=False, clear=False).render_menu(
        "Choose a story", ["First", "Second"], hint="(pick one)"
    )
    out = buf.getvalue()
    assert "Choose a story" in out
    assert "1) First" in out
    assert "2) Second" in out
    assert "(pick one)" in out
    assert "\033" not in out


def test_menu_renders_notice_when_given() -> None:
    buf = io.StringIO()
    Renderer(buf, color=False, clear=False).render_menu(
        "Pick", ["A"], hint="(pick)", notice="Try again."
    )
    assert "Try again." in buf.getvalue()


def test_plain_output_has_no_escape_codes() -> None:
    scene = Scene("a", "Hello world.", (Choice("go north", "b"),))
    out = render(scene, color=False)
    assert "\033" not in out
    assert "Title" in out
    assert "Hello world." in out
    assert "1) go north" in out


def test_color_output_contains_escape_codes() -> None:
    scene = Scene("a", "Lit.", (Choice("go", "b"),))
    out = render(scene, color=True)
    assert "\033[" in out
    assert "\033[0m" in out


def test_scene_with_no_choices_renders_an_ending() -> None:
    scene = Scene("end", "You rest by the fire.", ())
    out = render(scene, color=False)
    assert "THE END" in out
    assert "1)" not in out


# Both hints are conditional expressions, so coverage reads them as exercised
# after a single run; only asserting the rendered wording verifies either arm.


def test_choice_hint_names_the_commands_only_when_there_are_any() -> None:
    scene = Scene("a", "A fork.", (Choice("go north", "b"),))
    assert "(type a number)" in render(scene)
    hinted = render(scene, command_hint="'help' for commands")
    assert "(type a number, or 'help' for commands)" in hinted


def test_ending_hint_names_the_commands_only_when_there_are_any() -> None:
    scene = Scene("end", "You rest by the fire.", ())
    assert "(this is an ending)" in render(scene)
    hinted = render(scene, command_hint="'help' for commands")
    assert "(type 'help' for commands)" in hinted
    assert "this is an ending" not in hinted


def test_long_text_wraps_within_width() -> None:
    scene = Scene("a", "word " * 40, ())
    out = render(scene, color=False, width=30)
    assert all(len(line) <= 30 for line in out.splitlines())


def test_art_is_rendered_verbatim() -> None:
    art = "  /\\_/\\\n ( o.o )"
    scene = Scene("a", "A cat.", ())
    out = render(scene, color=False, art=art)
    assert "  /\\_/\\" in out
    assert " ( o.o )" in out


class _FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_should_colorize_true_for_tty_without_no_color(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert should_colorize(_FakeTTY()) is True


def test_should_colorize_honors_no_color(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert should_colorize(_FakeTTY()) is False


def test_should_colorize_false_for_non_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert should_colorize(io.StringIO()) is False


def test_should_colorize_handles_a_stream_that_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    closed = io.StringIO()
    closed.close()  # isatty() now raises ValueError on the closed stream
    assert should_colorize(closed) is False


def test_should_colorize_false_for_dumb_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "dumb")
    assert should_colorize(_FakeTTY()) is False


def test_clear_emits_escape_only_when_enabled() -> None:
    buf = io.StringIO()
    Renderer(buf, color=False, clear=True).clear()
    assert "\033[" in buf.getvalue()

    quiet = io.StringIO()
    Renderer(quiet, color=False, clear=False).clear()
    assert quiet.getvalue() == ""


def test_show_error_writes_text() -> None:
    buf = io.StringIO()
    renderer = Renderer(buf, color=False, clear=False)
    renderer.show_error("try again")
    assert "try again" in buf.getvalue()


def test_blank_lines_within_text_are_preserved() -> None:
    scene = Scene("a", "First paragraph.\n\nSecond paragraph.", ())
    out = render(scene, color=False)
    assert "First paragraph." in out
    assert "Second paragraph." in out


def test_locked_hints_render_below_choices() -> None:
    scene = Scene("a", "A hall.", (Choice("go north", "b"),))
    buf = io.StringIO()
    Renderer(buf, color=False, clear=False).render_scene(
        "Title",
        scene,
        None,
        list(enumerate(scene.choices)),
        locked=["The east door is barred."],
    )
    out = buf.getvalue()
    assert "1) go north" in out
    assert "- The east door is barred." in out


_LONG = "Offer the trainer silver, " + "and then a little more silver, " * 3 + "twice."


def test_long_choice_labels_wrap_under_their_first_word() -> None:
    scene = Scene("a", "A hall.", tuple(Choice(_LONG, "b") for _ in range(10)))
    lines = render(scene).splitlines()
    assert max(map(len, lines)) <= 70
    start = next(i for i, line in enumerate(lines) if line.startswith("    1) Offer"))
    assert lines[start + 1].startswith("       ")
    assert lines[start + 1][7] != " "
    # A two-digit number hangs one column deeper.
    tenth = next(i for i, line in enumerate(lines) if line.startswith("    10) Offer"))
    assert lines[tenth + 1].startswith("        ")
    assert lines[tenth + 1][8] != " "
    # Nothing is lost in the wrap.
    assert " ".join(_LONG.split()) in " ".join(" ".join(lines).split())


def test_wrapped_choice_styles_only_its_number() -> None:
    out = render(Scene("a", "A hall.", (Choice(_LONG, "b"),)), color=True)
    assert "    \033[1m\033[32m1)\033[0m Offer the trainer" in out


def test_empty_choice_label_still_shows_its_number() -> None:
    out = render(Scene("a", "A hall.", (Choice("", "b"),)))
    assert "    1) \n" in out


def test_long_locked_hints_and_menu_options_wrap() -> None:
    buf = io.StringIO()
    renderer = Renderer(buf, color=False, clear=False)
    renderer.render_scene("Title", Scene("a", "A.", ()), None, [], locked=[_LONG])
    renderer.render_menu("Pick", [_LONG], hint="(pick one)")
    lines = buf.getvalue().splitlines()
    assert max(map(len, lines)) <= 70
    hint = next(i for i, line in enumerate(lines) if line.startswith("    - Offer"))
    assert lines[hint + 1].startswith("      ")
    assert lines[hint + 1][6] != " "


def test_header_lines_render_under_the_title_rule() -> None:
    scene = Scene("a", "A hall.", (Choice("go north", "b"),))
    buf = io.StringIO()
    Renderer(buf, color=False, clear=False).render_scene(
        "Title",
        scene,
        None,
        list(enumerate(scene.choices)),
        header_lines=["vigor 3   charis 2"],
    )
    lines = buf.getvalue().splitlines()
    # The header sits directly beneath the underline, before the scene text.
    underline = next(i for i, line in enumerate(lines) if set(line.strip()) == {"="})
    assert lines[underline + 1].strip() == "vigor 3   charis 2"
    assert any("A hall." in line for line in lines[underline + 2 :])


def test_locked_hints_render_at_an_ending() -> None:
    scene = Scene("end", "Nowhere left to go.", ())
    buf = io.StringIO()
    Renderer(buf, color=False, clear=False).render_scene(
        "Title", scene, None, [], locked=["A sealed gate looms."]
    )
    out = buf.getvalue()
    assert "- A sealed gate looms." in out
    assert "THE END" in out
