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
    assert set(registered()) == {tool.__name__ for tool in tools.TOOLS}


def test_the_server_identifies_itself_with_the_package_version() -> None:
    built = server.build_server()
    assert built.name == "nanorpg"
    assert built.version == __version__
    assert built.instructions is not None


def test_each_tool_carries_its_docstring_as_the_description() -> None:
    advertised = registered()
    for tool in tools.TOOLS:
        assert tool.__doc__ is not None
        first_line = tool.__doc__.strip().splitlines()[0]
        description = advertised[tool.__name__].description
        assert description is not None
        assert description.startswith(first_line)


def test_schemas_are_derived_from_the_type_hints() -> None:
    schema = registered()["check_story"].input_schema

    # `path` is required and `overlays`/`max_states` are not, purely because of
    # how the function is annotated. Nothing here writes JSON Schema by hand.
    assert schema["required"] == ["path"]
    assert schema["properties"]["path"]["type"] == "string"
    assert schema["properties"]["max_states"]["type"] == "integer"


def test_the_bundle_tool_takes_an_object_not_a_path() -> None:
    schema = registered()["validate_bundle"].input_schema
    assert schema["required"] == ["bundle"]
    assert schema["properties"]["bundle"]["type"] == "object"


def test_a_tool_call_round_trips_through_the_server(tmp_path: Path) -> None:
    result = asyncio.run(
        server.build_server().call_tool(
            "validate_story", {"path": write_linear_story(tmp_path)}
        )
    )

    assert result.is_error is False
    assert result.structured_content == {"ok": True, "unreachable": []}


def test_a_content_error_comes_back_as_a_result_not_a_protocol_error(
    tmp_path: Path,
) -> None:
    result = asyncio.run(
        server.build_server().call_tool(
            "validate_story", {"path": str(tmp_path / "absent")}
        )
    )

    # A malformed story is an ordinary answer for an authoring tool. Surfacing it
    # as a protocol error would cost the agent the engine's message.
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    assert "not a story directory" in result.structured_content["error"]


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


def test_the_instructions_point_an_agent_at_the_schema_first() -> None:
    # The resources only prevent anything if an agent knows to read them before
    # writing, and the instructions block is the one thing it always sees.
    assert "nanorpg://schema" in server.INSTRUCTIONS


def test_main_serves_over_stdio(monkeypatch: Any) -> None:
    transports: list[str] = []

    def fake_run(self: Any, transport: str = "stdio", **kwargs: Any) -> None:
        transports.append(transport)

    monkeypatch.setattr(type(server.build_server()), "run", fake_run)

    server.main()

    assert transports == ["stdio"]
