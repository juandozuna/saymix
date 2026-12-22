from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from simulator import Simulator

from x32_mcp import nodes
from x32_mcp.console import Blocked, Console, side_effects
from x32_mcp.osc import OscLink, X32Error, X32Timeout
from x32_mcp.values import parse_line

DESTRUCTIVE = ["/-action/initall", "/-action/initlib", "/-action/initshow", "/-action/formatcard",
               "/-action/delsession", "/-action/setip", "/-prefs/ip"]


def changed_paths(result: dict[str, Any]) -> set[str]:
    return {parse_line(c["after"])[0] for c in result["changed"]}


def write(console: Console, line: str, label: str) -> dict[str, Any]:
    """console.write after a pause: change ids are millisecond timestamps, so fast writes would share one."""
    time.sleep(0.003)
    return console.write([line], label)


def link_pair(sim: Simulator, kind: str = "ch", pair: str = "1-2") -> None:
    sim.set(f"/config/{kind}link/{pair} ON")


# ---- write ----------------------------------------------------------------------------------------

def test_write_verifies_and_journals(console: Console, sim: Simulator) -> None:
    result = console.write(["/ch/01/mix/fader -5.0"], "fader")
    assert result["problems"] == []
    assert result["changed"] == [{"before": "/ch/01/mix/fader -oo", "after": "/ch/01/mix/fader -5.0"}]
    assert sim.writes == ["/ch/01/mix/fader -5.0"]
    assert console.history()[0]["id"] == result["change_id"]
    assert console.history()[0]["label"] == "fader"


def test_write_accepts_a_missing_leading_slash_and_double_slashes(console: Console, sim: Simulator) -> None:
    console.write(["ch/01//mix/fader -5.0"], "fader")
    assert sim.writes == ["/ch/01/mix/fader -5.0"]
    assert sim.line("/ch/01/mix/fader") == "/ch/01/mix/fader -5.0"


def test_write_of_the_same_value_changes_nothing(console: Console) -> None:
    console.write(["/ch/01/mix/fader -5.0"], "first")
    result = console.write(["/ch/01/mix/fader -5.0"], "again")
    assert result["changed"] == [] and result["problems"] == []


def test_write_tolerates_the_consoles_own_rounding(console: Console, sim: Simulator) -> None:
    result = console.write(["/ch/01/mix/fader -57.3"], "quiet")
    assert result["problems"] == []  # the desk may land on -57.2 or -57.4


def test_write_reports_values_the_console_ignored(console: Console, sim: Simulator) -> None:
    result = console.write(['/ch/01/config "Kick" 7 ZZ 5'], "config")
    assert len(result["problems"]) == 1 and "value 3: asked ZZ" in result["problems"][0]
    assert sim.tokens("/ch/01/config") == ['"Kick"', "7", "WH", "5"]  # the other values still applied


def test_write_partial_line_touches_only_the_values_given(console: Console, sim: Simulator) -> None:
    sim.set('/ch/01/config "Old" 7 RD 5')
    console.write(['/ch/01/config "New"'], "rename")
    assert sim.tokens("/ch/01/config") == ['"New"', "7", "RD", "5"]
    console.write(["/ch/01/config/color BL"], "colour")
    assert sim.tokens("/ch/01/config") == ['"New"', "7", "BL", "5"]


def test_write_a_double_quote_ends_the_string(console: Console, sim: Simulator) -> None:
    result = console.write(['/ch/01/config "Ki"ck" 2 RD'], "bad quote")
    assert sim.tokens("/ch/01/config")[0] == '"Ki"'
    assert result["problems"]


def test_write_to_an_unknown_parameter_raises_before_anything_is_sent(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="no parameter"):
        console.write(["/ch/01/mix/fader -5.0", "/ch/01/mix/bogus 1"], "typo")
    assert sim.writes == []


@pytest.mark.parametrize("char", ["\n", "\r", "\t", "\x00", "\x07", "\x1b"])
def test_write_refuses_control_characters(console: Console, sim: Simulator, char: str) -> None:
    with pytest.raises(X32Error, match="Control characters"):
        console.write([f'/ch/01/config "A{char}B"'], "control")
    assert sim.counters.packets == 0


def test_write_requires_a_value(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="No value"):
        console.write(["/ch/01/mix/fader"], "empty")
    assert sim.counters.packets == 0


def test_write_timeout_midway_is_journalled_and_undoable(console: Console, sim: Simulator,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    before = sim.dump()

    def lost(line: str) -> None:
        sim.set(line)
        raise X32Timeout("no reply")

    monkeypatch.setattr(console.link, "write_line", lost)
    with pytest.raises(X32Timeout, match="partly applied; undo c"):
        console.write(["/ch/01/mix/fader -5.0"], "flaky")
    monkeypatch.undo()
    assert console.history()[0]["incomplete"] is True
    console.undo()
    assert sim.dump() == before


def test_write_while_the_console_is_silent_times_out(sim: Simulator, tmp_path: Path) -> None:
    link = OscLink(sim.host, sim.port, timeout=0.05, retries=2)
    sim.silent = True
    with pytest.raises(X32Timeout):
        Console(link, tmp_path).write(["/ch/01/mix/fader -5.0"], "silent")
    assert sim.writes == []


# ---- guard ----------------------------------------------------------------------------------------

def spellings(path: str) -> list[str]:
    name = path.lstrip("/")
    return [path, name, "//" + name, "/" + name.replace("/", "//"), path.upper(), path + "/x", path + "/", " " + path]


@pytest.mark.parametrize("spelling", [s for base in DESTRUCTIVE for s in spellings(base)])
def test_guard_blocks_every_spelling_through_every_entry(console: Console, sim: Simulator, spelling: str) -> None:
    with pytest.raises(Blocked):
        console.write([f"{spelling} 1"], "attack")
    with pytest.raises(Blocked):
        console.command(spelling, 1, label="attack")
    with pytest.raises(Blocked):
        console.apply_state({spelling: f"{spelling} 1"})
    with pytest.raises(Blocked):
        console.guard(spelling)
    assert sim.counters.packets == 0


@pytest.mark.parametrize("spelling", ["/-action", "-action", "//-action", "/-ACTION", "/-action/"])
def test_guard_blocks_a_group_write_to_the_action_node(console: Console, sim: Simulator, spelling: str) -> None:
    with pytest.raises(Blocked):
        console.write([f"{spelling} 1 2 3"], "group")
    assert sim.counters.packets == 0


def test_guard_does_not_block_ordinary_commands(console: Console) -> None:
    for address in ("/-action/goscene", "/-action/gosnippet", "/-actions/initall", "/-prefs/ipx", "/ch/01/mix/fader",
                    "/save", "/load"):
        console.guard(address)


def test_blocked_message_tells_the_agent_not_to_work_around_it(console: Console) -> None:
    with pytest.raises(Blocked, match="X32_ALLOW_DESTRUCTIVE=1.*Do not work around"):
        console.guard("/-action/initall")


def test_guard_lets_everything_through_when_enabled(sim: Simulator, tmp_path: Path) -> None:
    link = OscLink(sim.host, sim.port, timeout=0.1, retries=2)
    console = Console(link, tmp_path, allow_destructive=True)
    for path in DESTRUCTIVE:
        for spelling in spellings(path):
            console.guard(spelling)
    result = console.command("/-action/initall", label="wipe")
    assert result["undoable"] is False
    with pytest.raises(X32Error) as info:  # the node does not exist on the simulator, but nothing blocks it
        console.write(["/-action/initall 1"], "wipe")
    assert not isinstance(info.value, Blocked)
    link.close()


# ---- side effects ---------------------------------------------------------------------------------

@pytest.mark.parametrize(("path", "expected"), [
    ("/ch/01/mix/fader", ["/ch/02/mix"]),
    ("/ch/02/eq/3/g", ["/ch/01/eq/3"]),
    ("/ch/01/config/name", ["/ch/02/config"]),
    ("/ch/01/mix/03/level", ["/ch/02/mix/03"]),
    ("/bus/16/mix/03/level", ["/bus/15/mix/03"]),
    ("/auxin/03/preamp/trim", ["/auxin/04/preamp"]),
    ("/mtx/05/dyn/filter/f", ["/mtx/06/dyn/filter"]),
    ("/main/st/mix/fader", []),
    ("/dca/1", []),
    ("/ch/01", []),
])
def test_side_effects_name_the_linked_partner(path: str, expected: list[str]) -> None:
    assert side_effects([path]) == expected


def test_side_effects_of_inserts_headamps_and_links() -> None:
    inserts = side_effects(["/ch/05/insert/sel"])
    assert {"/ch/01/insert", "/bus/16/insert", "/main/m/insert", "/mtx/06/insert"} <= set(inserts)
    assert len(side_effects(["/headamp/005"])) == 128
    assert set(nodes.strip_nodes("ch", 2)) <= set(side_effects(["/config/chlink/1-2"]))
    assert set(nodes.strip_nodes("bus", 16)) <= set(side_effects(["/config/buslink"]))


def test_a_stolen_insert_is_reported_and_undone(console: Console, sim: Simulator) -> None:
    sim.set("/ch/05/insert ON POST FX1L")
    before = sim.dump()
    result = console.write(["/ch/06/insert ON POST FX1L"], "move insert")
    assert changed_paths(result) == {"/ch/05/insert", "/ch/06/insert"}
    assert sim.tokens("/ch/05/insert")[2] == "OFF" and sim.tokens("/ch/06/insert")[2] == "FX1L"
    assert console.undo(result["change_id"])["problems"] == []
    assert sim.dump() == before


def test_a_mirrored_partner_is_reported_and_undone(console: Console, sim: Simulator) -> None:
    link_pair(sim)
    before = sim.dump()
    result = console.write(["/ch/01/mix/fader -10.0", "/ch/01/mix/03/level -20.0"], "level")
    assert {"/ch/02/mix", "/ch/02/mix/03"} <= changed_paths(result)
    assert sim.tokens("/ch/02/mix")[1] == "-10.0"
    console.undo(result["change_id"])
    assert sim.dump() == before


def test_linked_strips_mirror_all_but_name_icon_source_and_pan(console: Console, sim: Simulator) -> None:
    link_pair(sim)
    console.write(['/ch/01/config "Lead" 9 GN 7', "/ch/01/mix/pan -30", "/ch/01/mix/mono ON"], "edit")
    assert sim.tokens("/ch/02/config") == ['"Ch02"', "1", "GN", "2"]  # only the colour follows
    assert sim.tokens("/ch/02/mix")[3] == "+100"
    assert sim.tokens("/ch/02/mix")[4] == "ON"


def test_switching_a_link_on_copies_the_odd_strip_and_is_undone(console: Console, sim: Simulator) -> None:
    sim.set('/ch/01/config "Kick" 3 RD 1')
    sim.set('/ch/02/config "Snare" 5 BL 2')
    sim.set("/ch/01/mix/fader -5.0")
    sim.set("/ch/02/mix/fader -9.0")
    sim.set("/ch/01/gate ON EXP2 -40.0 20.0 5 0.50 100 0")
    sim.set("/ch/01/eq/2 PEQ 1k97 +3.00 2.0")
    sim.set("/ch/01/mix/03 ON -20.0 +10 PRE 0")
    before = sim.dump()
    result = console.write(["/config/chlink/1-2 ON"], "link")
    assert {"/ch/02/gate", "/ch/02/eq/2", "/ch/02/mix", "/ch/02/mix/03", "/ch/02/config"} <= changed_paths(result)
    assert sim.tokens("/ch/02/config") == ['"Snare"', "5", "RD", "2"]  # colour copied; name, icon, source kept
    assert sim.tokens("/ch/02/mix")[1] == "-5.0" and sim.tokens("/ch/02/mix")[3] == "+100"
    assert sim.tokens("/ch/01/mix")[3] == "-100" and sim.tokens("/ch/01/mix/03")[2] == "-100"
    assert sim.tokens("/ch/02/gate") == sim.tokens("/ch/01/gate")
    console.undo(result["change_id"])
    assert sim.dump() == before


# ---- undo and history -----------------------------------------------------------------------------

def test_undo_latest(console: Console, sim: Simulator) -> None:
    write(console, "/ch/01/mix/fader -5.0", "one")
    write(console, "/ch/02/mix/fader -6.0", "two")
    result = console.undo()
    assert result["label"] == "two" and result["problems"] == [] and result["overwrote_later_changes"] == []
    assert sim.tokens("/ch/02/mix")[1] == "-oo" and sim.tokens("/ch/01/mix")[1] == "-5.0"
    assert console.undo()["label"] == "one"  # an undone change is skipped
    with pytest.raises(X32Error, match="Nothing to undo"):
        console.undo()


def test_undo_by_id_leaves_other_changes_alone(console: Console, sim: Simulator) -> None:
    first = write(console, "/ch/01/mix/fader -5.0", "one")
    write(console, "/ch/02/mix/fader -6.0", "two")
    assert console.undo(first["change_id"])["undid"] == first["change_id"]
    assert sim.tokens("/ch/01/mix")[1] == "-oo" and sim.tokens("/ch/02/mix")[1] == "-6.0"
    assert console.undo()["label"] == "two"


def test_undo_of_an_undo_redoes_the_change(console: Console, sim: Simulator) -> None:
    written = write(console, "/ch/01/mix/fader -5.0", "one")
    undone = console.undo()
    assert undone["label"] == "one" and sim.tokens("/ch/01/mix")[1] == "-oo"
    redone = console.undo(undone["change_id"])
    assert redone["label"] == "Undo: one" and sim.tokens("/ch/01/mix")[1] == "-5.0"
    history = {e["id"]: e for e in console.history()}
    assert history[written["change_id"]]["undone"] and history[undone["change_id"]]["undone"]
    assert not history[redone["change_id"]]["undone"]


def test_undo_reports_later_changes_it_overwrote(console: Console, sim: Simulator) -> None:
    first = write(console, "/ch/01/mix/fader -5.0", "one")
    write(console, "/ch/01/mix/fader -20.0", "two")
    result = console.undo(first["change_id"])
    assert result["overwrote_later_changes"] == ["/ch/01/mix/fader"]
    assert sim.tokens("/ch/01/mix")[1] == "-oo"


def test_undo_unknown_or_unrevertable_changes_raise(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="Nothing to undo"):
        console.undo()
    with pytest.raises(X32Error, match="No change"):
        console.undo("c1")
    command = console.command("/-action/goscene", 3, label="go scene")
    with pytest.raises(X32Error, match="changed nothing"):
        console.undo(command["change_id"])
    write(console, "/ch/01/mix/fader -5.0", "one")
    assert console.undo()["label"] == "one"  # the unrevertable command is skipped, not chosen


def test_history_is_newest_first_and_limited(console: Console) -> None:
    for n in range(5):
        write(console, f"/ch/01/mix/fader -{n + 1}.0", f"step {n}")
    assert [e["label"] for e in console.history(3)] == ["step 4", "step 3", "step 2"]
    assert all(e["undone"] is False for e in console.history())


def test_change_ids_are_unique(console: Console) -> None:
    ids = [console.command("/-action/goscene", n, label="go")["change_id"] for n in range(3)]
    ids += [console.write([f"/ch/0{n}/mix/fader -5.0"], "fader")["change_id"] for n in (1, 2, 3)]
    assert len(set(ids)) == len(ids)


def test_history_of_a_new_console_is_empty(console: Console) -> None:
    assert console.history() == []


# ---- commands -------------------------------------------------------------------------------------

def test_command_with_status_raises_when_refused(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="refused"):
        console.command("/copy", "scene", 5, 6, label="copy", expect_status=True)


def test_command_with_status_returns_the_reply(console: Console, sim: Simulator) -> None:
    sim.add_scene(5, "A")
    result = console.command("/copy", "scene", 5, 6, label="copy", expect_status=True)
    assert result["reply"] == ["scene", 1] and result["undoable"] is False
    assert sorted(sim.scenes) == [5, 6]
    assert sim.commands == [("/copy", ("scene", 5, 6))]


def test_command_with_before_state_can_be_undone(console: Console, sim: Simulator) -> None:
    sim.add_scene(5, "A")
    sim.set("/ch/01/mix/fader -5.0")
    mixed = sim.dump()
    result = console.command("/load", "scene", 5, label="load", before=console.take_state(), expect_status=True)
    assert result["undoable"] is True
    assert sim.tokens("/ch/01/mix")[1] == "-oo" and sim.tokens("/-show/prepos/current") == ["5"]
    console.undo(result["change_id"])
    assert {p: t for p, t in sim.dump().items() if not p.startswith("/-show")} == {
        p: t for p, t in mixed.items() if not p.startswith("/-show")}


# ---- apply_state and change_state -----------------------------------------------------------------

def test_apply_state_with_no_differences_writes_nothing(console: Console, sim: Simulator) -> None:
    assert console.apply_state(console.take_state()) == []
    assert sim.writes == []


def test_apply_state_toggles_links_and_restores_strips(console: Console, sim: Simulator) -> None:
    sim.set('/ch/02/config "Right" 5 BL 2')
    sim.set("/ch/02/mix/fader -9.0")
    sim.set("/ch/02/mix/pan +40")
    unlinked, unlinked_dump = console.take_state(), sim.dump()
    link_pair(sim)
    linked, linked_dump = console.take_state(), sim.dump()
    assert linked_dump != unlinked_dump
    assert console.apply_state(unlinked) == []
    assert sim.dump() == unlinked_dump
    assert console.apply_state(linked) == []
    assert sim.dump() == linked_dump


def test_apply_state_swaps_inserts_between_strips(console: Console, sim: Simulator) -> None:
    sim.set("/ch/05/insert ON POST FX1L")
    sim.set("/ch/06/insert ON PRE FX2R")
    target = {"/ch/05/insert": "/ch/05/insert ON PRE FX2R", "/ch/06/insert": "/ch/06/insert ON POST FX1L"}
    assert console.apply_state(target) == []
    assert sim.tokens("/ch/05/insert") == ["ON", "PRE", "FX2R"]
    assert sim.tokens("/ch/06/insert") == ["ON", "POST", "FX1L"]
    assert sim.writes[:2] == ["/ch/05/insert/sel OFF", "/ch/06/insert/sel OFF"]  # released before assigned


def test_apply_state_mutes_strips_first_and_unmutes_last(console: Console, sim: Simulator) -> None:
    sim.set("/ch/05/mix ON -10.0 ON +0 OFF -oo")
    target = console.read_many(["/ch/05/config", "/ch/05/eq/1", "/ch/05/mix"])
    target["/ch/05/config"] = '/ch/05/config "Vox" 4 GN 5'
    target["/ch/05/eq/1"] = sim.canonical("/ch/05/eq/1 PEQ 1k00 +2.00 1.0")
    target["/ch/05/mix"] = sim.canonical("/ch/05/mix ON -3.0 ON +0 OFF -oo")
    assert console.apply_state(target, mute_first=["/ch/05"]) == []
    assert sim.writes[0] == "/ch/05/mix/on OFF"
    assert sim.writes[-1] == target["/ch/05/mix"]
    assert set(sim.writes[1:-1]) == {target["/ch/05/config"], target["/ch/05/eq/1"]}
    assert sim.tokens("/ch/05/mix")[:2] == ["ON", "-3.0"]


def test_apply_state_returns_what_the_console_will_not_take(console: Console, sim: Simulator) -> None:
    left = console.apply_state({"/ch/01/config": '/ch/01/config "Kept" 2 ZZ 1'})
    assert len(left) == 1 and "value 3: asked ZZ" in left[0]
    assert sim.tokens("/ch/01/config")[0] == '"Kept"'


def test_change_state_applies_and_is_undoable(console: Console, sim: Simulator) -> None:
    before = sim.dump()
    result = console.change_state({"/ch/01/mix": sim.canonical("/ch/01/mix ON -5.0 ON +0 OFF -oo")}, "mix")
    assert result["verified"] is True and result["nodes_changed"] == 1
    assert sim.tokens("/ch/01/mix")[:2] == ["ON", "-5.0"]
    console.undo(result["change_id"])
    assert sim.dump() == before


def test_change_state_rolls_back_when_the_desk_refuses_a_value(console: Console, sim: Simulator) -> None:
    before = sim.dump()
    target = {"/ch/01/mix": sim.canonical("/ch/01/mix ON -5.0 ON +0 OFF -oo"),
              "/ch/02/config": '/ch/02/config "Zed" 2 ZZ 2'}
    with pytest.raises(X32Error, match="did not verify.*previous state was restored"):
        console.change_state(target, "bad")
    assert sim.dump() == before


# ---- snapshots ------------------------------------------------------------------------------------

def test_snapshots_round_trip(console: Console, sim: Simulator) -> None:
    sim.set('/ch/01/config "Kick" 3 RD 1')
    state = console.take_state()
    name = console.save_snapshot("Sound check!", state)
    assert name.endswith("-Sound-check") and name in console.list_snapshots()
    assert console.load_snapshot(name) == state
    sim.set("/ch/01/mix/fader -5.0")
    assert console.apply_state(console.load_snapshot(name)) == []
    assert sim.tokens("/ch/01/mix")[1] == "-oo"


def test_snapshot_without_state_reads_the_console(console: Console) -> None:
    name = console.save_snapshot("***")
    assert name.endswith("-snapshot")
    assert set(console.load_snapshot(name)) == set(nodes.snapshot_nodes())


def test_snapshots_are_listed_newest_first_and_unknown_ones_raise(console: Console) -> None:
    first = console.save_snapshot("a", {"/ch/01/mix/on": "/ch/01/mix/on OFF"})
    second = console.save_snapshot("b", {"/ch/01/mix/on": "/ch/01/mix/on OFF"})
    assert console.list_snapshots() == sorted([first, second], reverse=True)
    with pytest.raises(X32Error, match="No snapshot"):
        console.load_snapshot("nothing")


# ---- reading --------------------------------------------------------------------------------------

def test_read_and_tokens(console: Console) -> None:
    assert console.read("ch/01//mix/on") == "/ch/01/mix/on OFF"
    assert console.tokens("/ch/01/config") == ['"Ch01"', "1", "WH", "1"]
    with pytest.raises(X32Error, match="no parameter '/ch/77/mix'"):
        console.read("/ch/77/mix")


def test_read_many_survives_dropped_packets(console: Console, sim: Simulator) -> None:
    sim.drop_every = 4
    paths = [f"/ch/{i:02d}/mix" for i in range(1, 33)]
    state = console.read_many(paths)
    assert set(state) == set(paths) and sim.counters.dropped > 0


def test_read_many_raises_when_any_path_is_missing(console: Console) -> None:
    with pytest.raises(X32Error):
        console.read_many(["/ch/01/mix", "/ch/77/mix"])


def test_a_full_state_read_matches_the_node_tree(console: Console, sim: Simulator) -> None:
    state = console.take_state()
    assert len(state) == 2110
    assert state["/ch/01/mix"].startswith("/ch/01/mix OFF")


# ---- from_env -------------------------------------------------------------------------------------

def test_from_env_needs_a_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("X32_HOST", raising=False)
    with pytest.raises(X32Error, match="X32_HOST"):
        Console.from_env()


def test_from_env_reads_the_settings(monkeypatch: pytest.MonkeyPatch, sim: Simulator, tmp_path: Path) -> None:
    monkeypatch.setenv("X32_HOST", sim.host)
    monkeypatch.setenv("X32_PORT", str(sim.port))
    monkeypatch.setenv("X32_DATA_DIR", str(tmp_path / "mine"))
    monkeypatch.delenv("X32_ALLOW_DESTRUCTIVE", raising=False)
    console = Console.from_env()
    assert console.allow_destructive is False and (tmp_path / "mine" / "snapshots").is_dir()
    assert console.read("/ch/01/mix/on") == "/ch/01/mix/on OFF"
    monkeypatch.setenv("X32_ALLOW_DESTRUCTIVE", "1")
    assert Console.from_env().allow_destructive is True
    console.link.close()


def test_undo_of_a_change_on_many_strips_leaves_none_muted(console: Console, sim: Simulator) -> None:
    lines = [f"/ch/{n:02d}/{leaf}" for n in range(1, 9) for leaf in ("grp/dca %00000001", "mix/01/level -10.0")]
    before = console.take_state()
    console.write(lines, "many strips")
    sim.writes.clear()
    console.undo()
    assert not [w for w in sim.writes if "/mix/on OFF" in w]
    assert console.take_state() == before


def test_undo_of_a_link_restores_everything_the_desk_copied(console: Console) -> None:
    console.write(["/ch/01/mix/pan -20", "/ch/02/mix/pan 30", "/ch/02/eq/1/g 5"], "setup")
    before = console.take_state()
    console.write(["/config/chlink/1-2 ON"], "link")
    console.undo()
    assert console.take_state() == before
    console.write(["/config/chlink/1-2 ON"], "link")
    linked = console.take_state()
    console.write(["/config/chlink/1-2 OFF"], "unlink")
    console.undo()
    assert console.take_state() == linked


def test_refused_command_is_not_what_undo_picks(console: Console) -> None:
    console.write(["/ch/01/mix/fader -5.0"], "fader")
    with pytest.raises(X32Error, match="refused"):
        console.command("/load", "scene", 42, label="load", before=console.take_state(), expect_status=True)
    assert console.undo()["label"] == "fader"


def test_rolled_back_change_is_not_what_undo_picks(console: Console) -> None:
    console.write(["/ch/01/mix/fader -5.0"], "fader")
    with pytest.raises(X32Error, match="previous state was restored"):
        console.change_state({"/ch/02/config": '/ch/02/config "Zed" 2 ZZ 2'}, "bad colour")
    assert console.undo()["label"] == "fader"


def test_damaged_journal_line_does_not_break_undo(console: Console) -> None:
    console.write(["/ch/01/mix/fader -5.0"], "fader")
    with (console.data_dir / "journal.jsonl").open("a") as f:
        f.write('{"id": "c1", "lab\n')
    assert console.undo()["label"] == "fader"
