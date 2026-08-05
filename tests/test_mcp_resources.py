"""The resource surface: that every resource is *derived*, and stays derived.

The point of these resources is that none of them is a second copy of anything.
So the assertions worth making are the ones that fail when a copy sneaks back in
or when the thing being sliced moves: the reference really is the README's own
section, the starter story really is the scaffold's literal, and the addon list
really is the live registry.

Deliberately **no byte-equality check against the working tree's README**.
Distribution metadata is snapshotted at install time, so such a test would go red
after every ordinary docs edit until the package was reinstalled. What is
asserted instead is structure -- that the slice begins where it should, ends
where it should, and carries the fields an author needs.
"""

from __future__ import annotations

import json
from email.message import Message
from importlib.metadata import PackageNotFoundError
from typing import Any

import pytest

from nanorpg.engine.extensions import ADDON_REGISTRY, Addon
from nanorpg.engine.scaffold import SCAFFOLD_DIRS, SCAFFOLD_FILES
from nanorpg_mcp import resources


def test_the_reference_is_the_readme_section_it_names() -> None:
    text = resources.schema_reference()

    assert text.startswith(resources.SCHEMA_HEADING + "\n")
    # It stops at the next second-level heading rather than running on into the
    # rest of the README -- and drops the rule that separates the two.
    assert "\n## " not in text
    assert not text.rstrip().endswith("---")


def test_the_reference_carries_the_fields_an_author_needs() -> None:
    text = resources.schema_reference()

    # A spot-check of each sub-section, so a restructure that drops half the
    # reference on the floor is caught rather than served.
    for marker in (
        "### `meta.json`",
        "### Scenes (`scenes/*.json`)",
        "### Choices",
        "### Conditions (`if`)",
        "### Effects (`effect`)",
        "### A complete minimal story",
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


def test_an_uninstalled_distribution_is_reported_as_such(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def absent(_name: str) -> Any:
        raise PackageNotFoundError(_name)

    monkeypatch.setattr(resources, "metadata", absent)

    with pytest.raises(resources.ResourceError, match="is not installed"):
        resources.schema_reference()


def test_a_distribution_without_a_long_description_is_reported_as_such(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resources, "metadata", lambda _name: Message())

    with pytest.raises(resources.ResourceError, match="no long description"):
        resources.schema_reference()


def test_every_resource_is_uniquely_addressed_and_fully_described() -> None:
    uris = [resource.uri for resource in resources.RESOURCES]

    assert len(set(uris)) == len(uris)
    for resource in resources.RESOURCES:
        assert resource.uri.startswith("nanorpg://")
        assert resource.name and resource.description and resource.mime_type
        assert resource.read() != ""
