"""Each tool through the MCP client: the console lines it writes, and that undo brings the desk back."""

from __future__ import annotations

from typing import Any

import pytest
from simulator import Simulator

from x32_mcp.console import Console
from x32_mcp.server import build_server

CASES: list[tuple[str, dict[str, Any], list[str]]] = [
    ("x32_set_fader", {"strips": ["ch 1", "dca 2"], "db": -5}, ["/ch/01/mix/fader -5.0", "/dca/2/fader -5.0"]),
    ("x32_mute", {"strips": ["ch 3", "main"], "muted": True}, ["/ch/03/mix/on OFF", "/main/st/mix/on OFF"]),
    ("x32_send", {"strips": ["ch 1"], "to": "bus 4", "level_db": -10}, ["/ch/01/mix/04/level -10.0"]),
    ("x32_send", {"strips": ["ch 1"], "to": "bus 4", "pan": 20, "tap": "PRE"},
     ["/ch/01/mix/03/pan 20", "/ch/01/mix/03/type PRE"]),
    ("x32_groups", {"strips": ["ch 1"], "dca": [1, 8], "mute_groups": [2]},
     ["/ch/01/grp/dca %10000001", "/ch/01/grp/mute %000010"]),
    ("x32_mute_group", {"group": 3, "active": True}, ["/config/mute/3 ON"]),
    ("x32_link", {"strips": ["ch 6"], "linked": True}, ["/config/chlink/5-6 ON"]),
    ("x32_label", {"labels": [{"strip": "ch 7", "name": "Vox", "color": "ye"}]},
     ['/ch/07/config/name "Vox"', "/ch/07/config/color YE"]),
    ("x32_insert", {"strip": "ch 5", "effect": "FX5L", "on": True}, ["/ch/05/insert/sel FX5L", "/ch/05/insert/on ON"]),
    ("x32_output_patch", {"group": "aux", "outputs": [2], "source": "ch 5"}, ["/outputs/aux/02/src 30"]),
    ("x32_write", {"lines": ["/ch/09/eq/1/g 3"], "label": "eq"}, ["/ch/09/eq/1/g 3"]),
]


@pytest.fixture
def tools(console: Console) -> dict[str, Any]:
    class Collect:
        def __init__(self) -> None:
            self.found: dict[str, Any] = {}

        def tool(self, **_: Any) -> Any:
            return lambda f: self.found.setdefault(f.__name__, f)

    from importlib import import_module

    from x32_mcp.server import MODULES

    assert build_server(console)
    collect = Collect()
    for name in MODULES:
        import_module(f"x32_mcp.tools.{name}").register(collect, console)
    return collect.found


@pytest.mark.parametrize(("name", "args", "lines"), CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_tool_writes_the_right_lines_and_undoes(tools, console: Console, sim: Simulator, name, args, lines) -> None:
    if name == "x32_label":
        from x32_mcp.tools.mixing import LabelItem
        args = {"labels": [LabelItem(**i) for i in args["labels"]]}
    before = console.take_state()
    sim.writes.clear()
    result = tools[name](**args)
    assert sorted(sim.writes) == sorted(lines)
    assert not result.get("problems")
    tools["x32_undo"]()
    assert console.take_state() == before


def test_fade_lands_exactly_and_undo_returns_to_the_start(tools, console: Console) -> None:
    tools["x32_set_fader"](strips=["ch 1"], db=-5)
    tools["x32_fade"](targets=["ch 1"], to_db=-20, seconds=0.2)
    assert console.tokens("/ch/01/mix/fader") == ["-20.0"]
    tools["x32_undo"]()
    assert console.tokens("/ch/01/mix/fader") == ["-5.0"]


@pytest.mark.parametrize("target", ["5", 5.0, 5])
def test_raw_delete_of_a_used_scene_is_refused_in_every_spelling(tools, sim: Simulator, target) -> None:
    sim.add_scene(5, "Show A")
    with pytest.raises(Exception, match="slot"):
        tools["x32_command"]("/delete", ["scene", target])
    assert not sim.commands


@pytest.mark.parametrize(("name", "args"), [
    ("x32_command", {"address": "/-action/initall", "args": [1]}),
    ("x32_command", {"address": "/-action/delmarker", "args": [2]}),
    ("x32_command", {"address": "/-action/init*", "args": [1]}),
    ("x32_write", {"lines": ["/-action/formatcard 1"], "label": "x"}),
    ("x32_write", {"lines": ["/-prefs/ip/addr 10 0 0 9"], "label": "x"}),
    ("x32_xlive", {"action": "delete_session", "number": 3}),
    ("x32_xlive", {"action": "format_card"}),
])
def test_irreversible_commands_are_refused_through_every_tool(tools, sim: Simulator, name, args) -> None:
    with pytest.raises(Exception, match="cannot be undone|Wildcards"):
        tools[name](**args)
    assert not [w for w in sim.writes if "-action" in w or "-prefs" in w]


def test_reorder_updates_a_scene_and_keeps_its_old_version(tools, sim: Simulator) -> None:
    sim.add_scene(5, "Show A", "version one")
    result = tools["x32_move_strips"](strips=["ch 3"], to=1, save="update_scene", scene=5)
    assert result["verified"]
    assert result["scene"]["previous_version_copied_to"] == 99


def test_scene_request_is_honoured_when_the_order_is_already_right(tools) -> None:
    result = tools["x32_move_strips"](strips=["ch 5"], to=5, save="new_scene", scene_name="Keep")
    assert result["scene"]["name"] == "Keep"


def test_buses_refuse_matrix_only_eq_types_and_main_has_no_key(tools) -> None:
    from x32_mcp.tools.processing import EqBand
    with pytest.raises(Exception, match="only has the types"):
        tools["x32_eq"](strips=["bus 1"], bands=[EqBand(band=1, type="LR24")])
    with pytest.raises(Exception, match="key source"):
        tools["x32_compressor"](strips=["main"], key_source="ch 1")
    main = tools["x32_strip"]("main")
    assert "key_source" not in main["dynamics"]
    assert "pan" in main


def test_switching_the_oscillator_is_confirmed(tools, sim: Simulator, console: Console) -> None:
    assert tools["x32_oscillator"](on=True)["switch"]["problems"] == []
    assert console.tokens("/-stat/osc/on") == ["ON"]


def test_scene_tool_keeps_sixteen_characters_and_reports_changes(tools, sim: Simulator, console: Console) -> None:
    sim.add_scene(5, "Old")
    assert tools["x32_scenes"]("save", slot=5, name="Acustico Navidad")["name"] == "Acustico Navidad"
    renamed = tools["x32_scenes"]("rename", slot=5, name="Navidad acústica 2026")
    assert renamed["name"] == "Navidad acustica"
    assert renamed["adjusted"]["name"]["asked"] == "Navidad acústica 2026"
