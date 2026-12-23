"""The MCP shell: that everything is registered, and that ``main`` serves stdio.

The tool *behavior* is ``test_mcp_tools.py``'s job and the resource *content* is
``test_mcp_resources.py``'s. What is worth asserting here is the wiring the shell
exists to provide -- and that the SDK really does derive each tool's schema from
the type hints, since that is the assumption letting ``tools`` stay free of
hand-written JSON Schema.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from nanorpg import __version__
from nanorpg_mcp import resources, server, tools


def registered() -> dict[str, Any]:
    """Every tool the built server advertises, by name."""
    listed = asyncio.run(server.build_server().list_tools())
    return {tool.name: tool for tool in listed}


def advertised_resources() -> dict[str, Any]:
    """Every resource the built server advertises, by URI."""
    listed = asyncio.run(server.build_server().list_resources())
    return {str(resource.uri): resource for resource in listed}


def write_linear_story(root: Path) -> str:
    """The smallest story that validates: a start scene and an ending."""
    (root / "scenes").mkdir(parents=True)
    (root / "art").mkdir(parents=True)
    (root / "meta.json").write_text(
        json.dumps({"title": "Test", "start": "a"}), encoding="utf-8"
    )
    (root / "scenes" / "s.json").write_text(
        json.dumps(
            {
                "a": {"text": "A hall.", "choices": [{"label": "on", "goto": "b"}]},
                "b": {"text": "The end."},
            }
        ),
        encoding="utf-8",
    )
    return str(root)


def test_every_tool_function_is_registered() -> None:
    # Registration is a loop over TOOLS rather than a stack of decorators, so a
    # tool cannot be written and then silently left unregistered -- assert it.
    assert set(registered()) == {spec.fn.__name__ for spec in tools.TOOLS}


def test_each_tool_advertises_its_behavior_hints() -> None:
    advertised = registered()
    for spec in tools.TOOLS:
        hints = advertised[spec.fn.__name__].annotations
        assert hints is not None
        assert hints.title == spec.title
        assert hints.read_only_hint is spec.read_only
        assert hints.destructive_hint is spec.destructive
        assert hints.idempotent_hint is spec.idempotent
        assert hints.open_world_hint is False


def test_the_server_identifies_itself_with_the_package_version() -> None:
    built = server.build_server()
    assert built.name == "nanorpg"
    assert built.version == __version__
    assert built.instructions is not None


def test_each_tool_carries_its_docstring_as_the_description() -> None:
    advertised = registered()
    for spec in tools.TOOLS:
        assert spec.fn.__doc__ is not None
        first_line = spec.fn.__doc__.strip().splitlines()[0]
        description = advertised[spec.fn.__name__].description
        assert description is not None
        assert description.startswith(first_line)


def test_schemas_are_derived_from_the_annotated_type_hints() -> None:
    schema = registered()["check_story"].input_schema
    props = schema["properties"]

    # Required-ness, enums, bounds and descriptions all come from the
    # annotations. Nothing here writes JSON Schema by hand.
    assert schema["required"] == ["path"]
    assert props["depth"]["enum"] == ["quick", "full"]
    assert props["max_states"]["minimum"] == 1
    for name in ("path", "depth", "overlays", "max_states"):
        assert props[name]["description"], name


def test_every_parameter_of_every_tool_is_described() -> None:
    # A small model reads the schema, not the source: an undescribed argument
    # is one it has to guess at.
    for name, tool in registered().items():
        for param, prop in tool.input_schema["properties"].items():
            assert prop.get("description"), f"{name}.{param}"


def test_a_tool_call_round_trips_through_the_server(tmp_path: Path) -> None:
    result = asyncio.run(
        server.build_server().call_tool(
            "check_story", {"path": write_linear_story(tmp_path)}
        )
    )

    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["verdict"] == "clean"


def test_a_bad_path_comes_back_as_a_result_not_a_protocol_error(
    tmp_path: Path,
) -> None:
    result = asyncio.run(
        server.build_server().call_tool(
            "check_story", {"path": str(tmp_path / "absent")}
        )
    )

    # An unusable argument is an ordinary answer for an authoring tool, with a
    # next step; a protocol error would cost the agent both.
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    assert "nothing exists at" in result.structured_content["error"]


def test_every_resource_is_registered_with_its_metadata() -> None:
    # Same guarantee the tool loop gives: registration is a loop over the
    # registry, so a resource cannot be written and left unserved.
    advertised = advertised_resources()

    assert set(advertised) == {resource.uri for resource in resources.RESOURCES}
    for resource in resources.RESOURCES:
        served = advertised[resource.uri]
        assert served.name == resource.name
        assert served.description == resource.description
        assert served.mime_type == resource.mime_type


def test_a_resource_read_round_trips_through_the_server() -> None:
    contents = list(
        asyncio.run(server.build_server().read_resource("nanorpg://schema"))
    )

    assert len(contents) == 1
    assert contents[0].mime_type == "text/markdown"
    assert contents[0].content == resources.schema_reference()


def test_the_instructions_lay_out_the_workflow_by_tool_name() -> None:
    # The instructions block is the one thing an agent always sees; it must name
    # real tools, in the order they are used.
    text = server.INSTRUCTIONS
    order = [text.index(name) for name in ("new_story", "write_scene", "check_story")]
    assert order == sorted(order)
    assert "get_reference" in text
    assert text.isascii()


def test_main_serves_over_stdio(monkeypatch: Any) -> None:
    transports: list[str] = []

    def fake_run(self: Any, transport: str = "stdio", **kwargs: Any) -> None:
        transports.append(transport)

    monkeypatch.setattr(type(server.build_server()), "run", fake_run)

    server.main()

    assert transports == ["stdio"]


def test_a_stub_region_round_trips_exactly_through_the_server(tmp_path: Path) -> None:
    # A slice author copies a skeleton stub's region declaration: read_scene
    # gives it, write_scene takes it back through schema validation unchanged.
    root = write_linear_story(tmp_path)
    region = {
        "exits": ["b"],
        "reads": {"flags": ["shut"], "items": ["key"], "vars": ["bond"]},
        "assume": {
            "none": ["shut"],
            "any": ["x", "y"],
            "vars": {"bond": {"gte": 0, "lte": 2}},
            "count": {"flags": ["x", "y"], "gte": 1},
        },
        "row": "a",
    }
    scene = {
        "text": "A hall.",
        "region": region,
        "choices": [
            {"label": "on", "goto": "b", "if": {"vars": {"bond": {"lte": 2}}}},
            {"label": "off", "goto": "b", "if": {"vars": {"bond": {"gt": 2}}}},
        ],
    }
    built = server.build_server()
    asyncio.run(
        built.call_tool("write_scene", {"path": root, "scene_id": "a", **scene})
    )
    read = asyncio.run(built.call_tool("read_scene", {"path": root, "scene_id": "a"}))
    assert read.structured_content is not None
    copied = read.structured_content["scene"]
    assert copied["region"] == region
    asyncio.run(
        built.call_tool("write_scene", {"path": root, "scene_id": "a", **copied})
    )
    on_disk = json.loads((Path(root) / "scenes" / "s.json").read_text("utf-8"))
    assert on_disk["a"]["region"] == region
