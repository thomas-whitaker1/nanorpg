"""The resource surface: that every resource is *derived*, and stays derived.

The point of these resources is that none of them is a second copy of anything.
So the assertions worth making are the ones that fail when a copy sneaks back in
or when the thing being sliced moves: the reference really is the story format
document, the starter story really is the scaffold's literal, and the addon list
really is the live registry.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import get_args

import pytest

from nanorpg.engine.extensions import ADDON_REGISTRY, Addon
from nanorpg.engine.scaffold import SCAFFOLD_DIRS, SCAFFOLD_FILES
from nanorpg_mcp import resources
from nanorpg_mcp.results import topic_for

DOCS = Path(resources.__file__).resolve().parents[2] / "docs"


def test_the_reference_is_the_story_format_document() -> None:
    assert resources.schema_reference() == (DOCS / "STORY_FORMAT.md").read_text("utf-8")


def test_the_reference_carries_the_fields_an_author_needs() -> None:
    text = resources.schema_reference()

    # A spot-check of each sub-section, so a restructure that drops half the
    # reference on the floor is caught rather than served.
    for marker in (
        "## `meta.json`",
        "## Scenes (`scenes/*.json`)",
        "## Choices",
        "## Conditions (`if`)",
        "## Effects (`effect`)",
        "## A complete minimal story",
    ):
        assert marker in text
    # The operator table is the single most likely thing for an agent to guess
    # wrong, which is most of why this resource exists.
    assert "`eq`, `ne`, `lt`, `lte`, `gt`, `gte`" in text


def test_the_minimal_story_is_the_scaffold_literal() -> None:
    served = json.loads(resources.minimal_story())

    assert served["directories"] == list(SCAFFOLD_DIRS)
    assert served["files"] == {
        relative: json.loads(text) for relative, text in SCAFFOLD_FILES
    }


def test_the_minimal_story_is_served_parsed_not_as_embedded_text() -> None:
    # An agent comparing its draft against this wants objects, not JSON inside
    # JSON, so the scaffold's file *text* is parsed on the way out.
    files = json.loads(resources.minimal_story())["files"]

    assert files["meta.json"]["start"] == "porch"
    assert isinstance(files["scenes/story.json"]["porch"]["choices"], list)


def test_the_addon_list_is_the_live_registry() -> None:
    served = json.loads(resources.declarable_addons())["addons"]

    assert [entry["name"] for entry in served] == sorted(ADDON_REGISTRY)
    # Every summary says something; an addon added with no docstring would be
    # announced by name alone, which is the fallback below.
    assert all(entry["summary"] for entry in served)


def test_an_addon_without_a_docstring_falls_back_to_its_class_name() -> None:
    class Undocumented(Addon):
        pass

    Undocumented.__doc__ = None

    assert resources._summary(Undocumented) == "Undocumented"


def test_a_section_running_to_the_end_of_the_document_is_served_whole() -> None:
    # The slice's other arm: no following second-level heading to stop at.
    text = "# Title\n\n## Only\n\nbody\n"

    assert resources._section(text, "## Only") == "## Only\n\nbody\n"


def test_a_renamed_heading_is_reported_not_served_empty() -> None:
    with pytest.raises(resources.ResourceError, match="no longer has a"):
        resources._section("# Title\n\nbody\n", "## Absent")


def test_every_resource_is_uniquely_addressed_and_fully_described() -> None:
    uris = [resource.uri for resource in resources.RESOURCES]

    assert len(set(uris)) == len(uris)
    for resource in resources.RESOURCES:
        assert resource.uri.startswith("nanorpg://")
        assert resource.name and resource.description and resource.mime_type
        assert resource.read() != ""


# --------------------------------------------------------------------------- #
# Topics: the same sources, a section at a time
# --------------------------------------------------------------------------- #


def test_the_topic_enum_and_the_topic_table_agree() -> None:
    assert list(get_args(resources.TopicName)) == list(resources.TOPICS)


@pytest.mark.parametrize("topic", list(resources.TOPICS))
def test_every_topic_serves_its_own_section(topic: str) -> None:
    text = resources.reference(topic)
    assert text.strip()
    if topic not in {"overview", "addons"}:
        # A slice starts at its heading and stops before the next sibling.
        heading = text.splitlines()[0]
        assert heading.startswith(("## ", "### "))
        assert f"\n{heading.split(' ')[0]} " not in text


def test_the_overview_lists_every_other_topic() -> None:
    overview = resources.reference("overview")
    for name in resources.TOPICS:
        if name != "overview":
            assert f"- {name}: " in overview
    assert overview.isascii()


def test_every_topic_a_fix_can_point_at_exists() -> None:
    for message in ("condition", "effect", "choice", "meta.json", "art", "scene"):
        assert topic_for(message) in resources.TOPICS


def test_a_subsection_stops_at_its_next_sibling_not_inside_a_code_fence() -> None:
    text = "## A\n\n### B\n\n```sh\n### not a heading\n```\n\n#### deeper\n\n### C\n"
    assert resources._section(text, "### B") == (
        "### B\n\n```sh\n### not a heading\n```\n\n#### deeper\n"
    )


# --------------------------------------------------------------------------- #
# The guide: packaged copy, else the checkout's
# --------------------------------------------------------------------------- #


def test_the_guide_prefers_the_copy_built_into_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / resources.GUIDE_FILE).write_text("# Built copy\n", encoding="utf-8")
    monkeypatch.setattr(resources.package_files, "files", lambda _name: tmp_path)
    assert resources.guide_text() == "# Built copy\n"


def test_a_checkout_reads_the_guide_from_docs() -> None:
    # This test runs from an editable install: no copy inside the package.
    repo = Path(resources.__file__).resolve().parents[2]
    assert resources.guide_text() == (repo / "docs" / "AUTHORING.md").read_text(
        encoding="utf-8"
    )


def test_a_missing_guide_is_reported_not_served_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resources.package_files, "files", lambda _name: tmp_path)
    monkeypatch.setattr(resources, "__file__", str(tmp_path / "a" / "b" / "c.py"))
    with pytest.raises(
        resources.ResourceError, match=r"AUTHORING\.md is not in this install"
    ):
        resources.guide_text()


def test_the_build_hook_copies_the_docs_into_the_built_package(
    tmp_path: Path,
) -> None:
    repo = Path(resources.__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "_build_hooks", repo / "_build_hooks.py"
    )
    assert spec is not None and spec.loader is not None
    hooks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hooks)

    copied = hooks.copy_docs(repo, tmp_path / "build" / "lib")

    package = tmp_path / "build" / "lib" / "nanorpg_mcp"
    # Exactly the documents the server reads, byte for byte.
    assert copied == [package / resources.FORMAT_FILE, package / resources.GUIDE_FILE]
    for path in copied:
        assert path.read_bytes() == (DOCS / path.name).read_bytes()


@pytest.mark.parametrize(
    "name",
    [
        "../README.md",
        "AUTHORING.md",
        "MCP.md",
        "STORY_FORMAT.md",
        "design/compositional-check.md",
    ],
)
def test_links_between_the_docs_resolve(name: str) -> None:
    # The reference is split over several files, so a moved heading or file
    # would leave a dead link no other test sees.
    path = (DOCS / name).resolve()
    text = re.sub(r"```.*?```", "", path.read_text("utf-8"), flags=re.DOTALL)
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if "://" in target:
            continue
        file, _, anchor = target.partition("#")
        linked = (path.parent / file).resolve() if file else path
        assert linked.exists(), target
        if anchor:
            headings = re.findall(r"^#+ (.+)$", linked.read_text("utf-8"), re.MULTILINE)
            slugs = {
                re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings
            }
            assert anchor in slugs, target
