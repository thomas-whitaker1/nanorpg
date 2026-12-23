"""Scene-graph export: the DOT and Mermaid formatters and their file output."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanorpg.engine.graph import (
    DEFAULT_FORMAT,
    GRAPH_FORMATS,
    LABEL_MODES,
    to_dot,
    to_mermaid,
    write_graph,
)
from nanorpg.engine.models import Choice, Condition, ContentError, Scene, Story


def make_story(
    scenes: dict[str, Scene], *, start: str = "a", title: str = "T"
) -> Story:
    return Story(title=title, start=start, scenes=scenes, art={})


def _linear() -> Story:
    """Two scenes: a start with one free choice into an ending."""
    return make_story(
        {
            "a": Scene("a", "A hallway.", (Choice("Walk on", "b"),)),
            "b": Scene("b", "The end."),
        }
    )


# --------------------------------------------------------------------------- #
# DOT
# --------------------------------------------------------------------------- #


def test_dot_emits_a_digraph_with_nodes_and_edges() -> None:
    text = to_dot(_linear())
    assert text.startswith("// nanorpg story graph:")
    assert "digraph story {" in text
    assert text.endswith("}\n")
    assert '"a" [label="a", penwidth=2];' in text
    assert '"a" -> "b" [label="Walk on"];' in text


def test_dot_marks_endings_the_start_and_unreachable_scenes() -> None:
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("on", "b"),)),
            "b": Scene("b", "B"),
            "orphan": Scene("orphan", "Nobody links here.", (Choice("back", "a"),)),
        }
    )
    text = to_dot(story)
    assert '"b" [label="b", shape=doubleoctagon];' in text
    assert '"a" [label="a", penwidth=2];' in text
    assert '"orphan" [label="orphan", style=dashed];' in text


def test_dot_styles_gated_and_once_edges_differently() -> None:
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("free", "b"),
                    Choice("gated", "b", condition=Condition(all_flags=("key",))),
                    Choice("single", "b", once=True),
                ),
            ),
            "b": Scene("b", "B"),
        }
    )
    text = to_dot(story)
    assert '"a" -> "b" [label="free"];' in text
    assert '"a" -> "b" [label="gated", style=dashed];' in text
    assert '"a" -> "b" [label="single", style=dotted];' in text


def test_dot_draws_a_gated_once_choice_as_gated() -> None:
    # Gating is the more interesting fact, so it wins when a choice is both.
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (Choice("both", "b", condition=Condition(items=("map",)), once=True),),
            ),
            "b": Scene("b", "B"),
        }
    )
    assert '[label="both", style=dashed];' in to_dot(story)


def test_dot_escapes_quotes_and_backslashes() -> None:
    story = make_story(
        {
            'say "hi"': Scene('say "hi"', "X", (Choice('a \\ b "c"', "b"),)),
            "b": Scene("b", "B"),
        },
        start='say "hi"',
    )
    text = to_dot(story)
    assert '"say \\"hi\\"" [label="say \\"hi\\"", penwidth=2];' in text
    assert 'label="a \\\\ b \\"c\\""' in text


def test_dot_flattens_and_truncates_the_title_and_labels() -> None:
    long_label = "Take the very long and rambling scenic route home again"
    story = make_story(
        {
            "a": Scene("a", "A", (Choice(long_label, "b"),)),
            "b": Scene("b", "B"),
        },
        title="A\nTwo-Line\tTitle",
    )
    text = to_dot(story)
    assert 'label="A Two-Line Title";' in text
    assert 'label="Take the very long and rambling sceni..."' in text


def test_dot_can_label_nodes_with_scene_text() -> None:
    story = make_story(
        {
            "a": Scene("a", "A hallway,\n  dimly lit.", (Choice("on", "b"),)),
            # A pure-patch scene from an expansion can carry empty text.
            "b": Scene("b", "   "),
        }
    )
    text = to_dot(story, "text")
    assert '"a" [label="a: A hallway, dimly lit.", penwidth=2];' in text
    assert '"b" [label="b", shape=doubleoctagon];' in text


# --------------------------------------------------------------------------- #
# Mermaid
# --------------------------------------------------------------------------- #


def test_mermaid_emits_a_flowchart_with_synthetic_node_ids() -> None:
    text = to_mermaid(_linear())
    assert text.startswith("%% nanorpg story graph: T")
    assert "flowchart LR" in text
    assert '  n0["a"]' in text
    assert '  n1(["b"])' in text  # an ending is a rounded terminus
    assert '  n0 -->|"Walk on"| n1' in text
    assert "  class n0 nanoStart;" in text


def test_mermaid_marks_unreachable_scenes() -> None:
    story = make_story(
        {
            "a": Scene("a", "A", (Choice("on", "b"),)),
            "b": Scene("b", "B"),
            "orphan": Scene("orphan", "Nobody links here."),
        }
    )
    text = to_mermaid(story)
    assert "  class n2 nanoUnreachable;" in text
    assert "  classDef nanoUnreachable stroke-dasharray:4 4;" in text


def test_mermaid_styles_gated_and_once_edges_differently() -> None:
    story = make_story(
        {
            "a": Scene(
                "a",
                "A",
                (
                    Choice("gated", "b", condition=Condition(none_flags=("hurt",))),
                    Choice("single", "b", once=True),
                ),
            ),
            "b": Scene("b", "B"),
        }
    )
    text = to_mermaid(story)
    assert '  n0 -.->|"gated"| n1' in text
    assert '  n0 ==>|"single"| n1' in text


def test_mermaid_escapes_hashes_and_quotes_in_labels() -> None:
    story = make_story(
        {
            "a": Scene("a", "A", (Choice('say "no" #1', "b"),)),
            "b": Scene("b", "B"),
        }
    )
    text = to_mermaid(story)
    assert '|"say #quot;no#quot; #35;1"|' in text


def test_mermaid_gives_an_unlabelled_choice_a_bare_arrow() -> None:
    # `|""|` is not valid Mermaid, and an empty label is legal content.
    story = make_story({"a": Scene("a", "A", (Choice("", "b"),)), "b": Scene("b", "B")})
    assert "  n0 --> n1" in to_mermaid(story)


def test_mermaid_can_label_nodes_with_scene_text() -> None:
    story = make_story(
        {
            "a": Scene("a", "A hallway.", (Choice("on", "b"),)),
            "b": Scene("b", ""),
        }
    )
    text = to_mermaid(story, "text")
    assert '  n0["a: A hallway."]' in text
    assert '  n1(["b"])' in text


# --------------------------------------------------------------------------- #
# Registry and file output
# --------------------------------------------------------------------------- #


def _road() -> Story:
    """A start, a middle part (m1, m2) and what lies past it."""
    return make_story(
        {
            "a": Scene("a", "A", (Choice("in", "m1"),)),
            "m1": Scene("m1", "M1", (Choice("on", "m2"), Choice("out", "far"))),
            "m2": Scene("m2", "M2", (Choice("end", "end"), Choice("back", "a"))),
            "far": Scene("far", "Far", (Choice("on", "end"),)),
            "end": Scene("end", "The end."),
        }
    )


def test_a_part_draws_its_links_out_but_not_what_lies_past() -> None:
    text = to_dot(_road(), part={"m1", "m2"})
    assert "outside the part drawn" in text
    assert '"far" [label="far", style=dotted];' in text
    assert '"a" [label="a", penwidth=2, style=dotted];' in text
    assert '"end" [label="end", shape=doubleoctagon, style=dotted];' in text
    assert '"m1" -> "far"' in text and '"m2" -> "a"' in text
    # Neither the links into the part nor those past it are drawn.
    assert '"a" -> "m1"' not in text and '"far" -> "end"' not in text
    assert "outside the part" not in to_dot(_road())


def test_a_mermaid_part_marks_what_lies_outside() -> None:
    text = to_mermaid(_road(), part={"m1"})
    assert "outside the part drawn" in text
    assert "classDef nanoElsewhere" in text
    # Only m1 and the two scenes it leads to are drawn; the start is not.
    nodes = [line.strip() for line in text.splitlines() if line.startswith("  n")]
    assert nodes[:3] == ['n0["far"]', 'n1["m1"]', 'n2["m2"]']
    assert "class n0 nanoElsewhere;" in text and "class n2 nanoElsewhere;" in text
    assert " nanoStart;" not in text
    assert text.count("-->") == 2


def test_the_registry_covers_every_advertised_format() -> None:
    assert set(GRAPH_FORMATS) == {"dot", "mermaid"}
    assert DEFAULT_FORMAT in GRAPH_FORMATS
    assert LABEL_MODES == ("id", "text")


def test_write_graph_writes_the_chosen_format(tmp_path: Path) -> None:
    out = tmp_path / "story.mmd"
    write_graph(_linear(), out, fmt="mermaid", labels="id")
    assert out.read_text(encoding="utf-8").startswith("%% nanorpg story graph:")


def test_write_graph_defaults_to_dot(tmp_path: Path) -> None:
    out = tmp_path / "story.dot"
    write_graph(_linear(), out)
    assert "digraph story {" in out.read_text(encoding="utf-8")


def test_write_graph_reports_an_unwritable_destination(tmp_path: Path) -> None:
    dest = tmp_path / "nope" / "story.dot"
    with pytest.raises(ContentError, match="could not write story graph"):
        write_graph(_linear(), dest)
