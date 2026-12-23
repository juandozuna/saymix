from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from typing import Any

from conftest import McpClient, result_data, result_text
from jsonschema import Draft202012Validator
from simulator import Simulator

from x32_mcp import server
from x32_mcp.console import Console

# Tools that server.INSTRUCTIONS tells the agent to use, plus the ones the tests below call.
NAMED_IN_INSTRUCTIONS = {"x32_overview", "x32_undo", "x32_history", "x32_snapshot", "x32_fade", "x32_swap_strips",
                         "x32_in_ears", "x32_remember_musician"}


class Recorder:
    """Stands in for the MCP server and records tool names as modules register them."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def tool(self, *args: Any, **kwargs: Any) -> Callable[..., Any]:
        def record(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.names.append(kwargs.get("name") or fn.__name__)
            return fn

        return record(args[0]) if args and callable(args[0]) else record


def test_every_module_registers_unique_x32_tool_names(console: Console) -> None:
    recorder = Recorder()
    for module in server.MODULES:
        import_module(f"x32_mcp.tools.{module}").register(recorder, console)
    assert recorder.names, "no tools registered"
    assert len(recorder.names) == len(set(recorder.names)), sorted(n for n in recorder.names if recorder.names.count(n) > 1)
    assert all(name.startswith("x32_") for name in recorder.names)


def test_all_tools_are_listed_with_descriptions_and_valid_schemas(client: McpClient) -> None:
    tools = client.tools()
    names = [tool.name for tool in tools]
    assert len(names) == len(set(names))
    assert len(names) == 57
    assert NAMED_IN_INSTRUCTIONS <= set(names)
    for tool in tools:
        assert tool.name.startswith("x32_")
        assert tool.description and tool.description.strip(), f"{tool.name} has no description"
        assert tool.input_schema.get("type") == "object", tool.name
        Draft202012Validator.check_schema(tool.input_schema)
        for name, prop in tool.input_schema.get("properties", {}).items():
            assert prop, f"{tool.name}.{name} has an empty schema"


def test_instructions_reach_the_client(client: McpClient) -> None:
    assert client.instructions == server.INSTRUCTIONS


def test_overview_describes_the_console_and_strips(client: McpClient, sim: Simulator) -> None:
    sim.set('/ch/01/config "Kick" 2 RD 1')
    sim.set("/ch/01/mix ON -5.0 ON +0 OFF -oo")
    result = client.call("x32_overview")
    assert not result.is_error, result_text(result)
    data = result_data(result)
    assert data["console"]["firmware"] == "4.06" and data["console"]["model"] == "X32"
    assert data["scene"] == {"current": None}
    assert '1 "Kick" RD on -5.0dB' in data["strips"]["ch"][0]
    assert any(line.startswith('2 "Ch02"') for line in data["strips"]["ch"])


def test_undo_through_the_tool_and_history(client: McpClient, console: Console, sim: Simulator) -> None:
    console.write(["/ch/01/mix/fader -5.0"], "fader test")
    history = result_data(client.call("x32_history"))
    assert history[0]["label"] == "fader test" and history[0]["undoable"] and not history[0]["undone"]
    result = client.call("x32_undo")
    assert not result.is_error, result_text(result)
    assert result_data(result)["label"] == "fader test" and result_data(result)["problems"] == []
    assert sim.tokens("/ch/01/mix")[1] == "-oo"
    assert result_data(client.call("x32_history"))[1]["undone"] is True


def test_an_x32_error_reaches_the_client_as_a_tool_error(client: McpClient) -> None:
    result = client.call("x32_undo")
    assert result.is_error
    assert "Nothing to undo" in result_text(result)


def test_swap_strips_end_to_end(client: McpClient, sim: Simulator) -> None:
    sim.set('/ch/03/config "Kick" 3 RD 3')
    sim.set('/ch/09/config "Snare" 4 BL 9')
    sim.set("/ch/03/mix ON -5.0 ON -20 OFF -oo")
    sim.set("/ch/09/mix ON -12.0 ON +30 OFF -oo")
    sim.set("/ch/03/eq/2 PEQ 1k97 +3.00 2.0")
    sim.set("/ch/09/eq/2 PEQ 400.0 -2.00 1.0")
    sim.set("/ch/03/mix/05 ON -10.0 +0 POST 0")
    before = sim.dump()
    result = client.call("x32_swap_strips", a="ch 3", b="ch 9")
    assert not result.is_error, result_text(result)
    data = result_data(result)
    assert data["verified"] is True and data["changed"] is True
    assert sim.tokens("/ch/03/config")[0] == '"Snare"' and sim.tokens("/ch/09/config")[0] == '"Kick"'
    assert sim.tokens("/ch/03/mix")[:2] == ["ON", "-12.0"] and sim.tokens("/ch/09/mix")[:2] == ["ON", "-5.0"]
    assert sim.tokens("/ch/03/mix")[3] == "+30" and sim.tokens("/ch/09/mix")[3] == "-20"
    assert sim.tokens("/ch/03/eq/2") == ["PEQ", "400.0", "-2.00", "1.0"]
    assert sim.tokens("/ch/09/eq/2") == ["PEQ", "1k97", "+3.00", "2.0"]
    assert sim.tokens("/ch/09/mix/05")[:2] == ["ON", "-10.0"] and sim.tokens("/ch/03/mix/05")[:2] == ["OFF", "-oo"]
    assert sim.tokens("/ch/03/mix")[0] == "ON" and sim.tokens("/ch/09/mix")[0] == "ON"  # unmuted again at the end

    undone = client.call("x32_undo", change_id=data["change_id"])
    assert not undone.is_error, result_text(undone)
    assert {p: t for p, t in sim.dump().items() if p.startswith("/ch/")} == {
        p: t for p, t in before.items() if p.startswith("/ch/")}
