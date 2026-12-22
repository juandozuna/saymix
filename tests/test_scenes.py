from __future__ import annotations

import pytest
from simulator import Simulator

from x32_mcp import scenes
from x32_mcp.console import Console
from x32_mcp.osc import X32Error


def load(console: Console, slot: int) -> None:
    console.command("/load", "scene", slot, label=f"load {slot}", expect_status=True)


def test_list_scenes_of_an_empty_console(console: Console) -> None:
    assert scenes.list_scenes(console) == {}
    assert scenes.current_scene(console) is None


def test_list_scenes_reads_names_and_notes(console: Console, sim: Simulator) -> None:
    sim.add_scene(0, "Opening", "first notes")
    sim.add_scene(42, "Encore")
    assert scenes.list_scenes(console) == {0: {"name": "Opening", "notes": "first notes"},
                                           42: {"name": "Encore", "notes": ""}}
    assert sim.line("/-show/showfile/scene/042") == '/-show/showfile/scene/042 "Encore" "" %000000000 1'
    assert sim.line("/-show/showfile/scene/043") == '/-show/showfile/scene/043 "" "" %000000000 0'


def test_a_full_show_lists_all_hundred_scenes(console: Console, sim: Simulator) -> None:
    for slot in range(100):
        sim.add_scene(slot, f"Song {slot}")
    listed = scenes.list_scenes(console)
    assert sorted(listed) == list(range(100)) and listed[99]["name"] == "Song 99"


def test_current_scene_follows_saves_and_loads(console: Console, sim: Simulator) -> None:
    scenes.save_scene(console, None, "First")
    assert scenes.current_scene(console) == 1
    sim.add_scene(7, "Seven")
    load(console, 7)
    assert scenes.current_scene(console) == 7


def test_new_scene_goes_to_the_first_free_slot_after_zero(console: Console, sim: Simulator) -> None:
    sim.add_scene(1, "Taken")
    result = scenes.save_scene(console, None, "Brand new", "some notes")
    assert result == {"scene": 2, "name": "Brand new", "previous_version_copied_to": None}
    assert scenes.list_scenes(console)[2] == {"name": "Brand new", "notes": "some notes"}
    assert sim.commands == [("/save", ("scene", 2, "Brand new", "some notes"))]


def test_new_scene_needs_a_name(console: Console, sim: Simulator) -> None:
    for name in (None, ""):
        with pytest.raises(X32Error, match="needs a name"):
            scenes.save_scene(console, None, name)
    assert sim.commands == []


def test_saving_into_an_empty_slot_needs_a_name(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="Scene 9 is empty, so it needs a name"):
        scenes.save_scene(console, 9)
    assert scenes.save_scene(console, 9, "Nine")["scene"] == 9
    assert sim.commands[-1][0] == "/save"


@pytest.mark.parametrize("slot", [-1, 100, 250])
def test_slots_outside_the_console_range_are_refused(console: Console, sim: Simulator, slot: int) -> None:
    with pytest.raises(X32Error, match="0 to 99"):
        scenes.save_scene(console, slot, "x")
    assert sim.commands == []


def test_new_scene_when_every_slot_is_taken(console: Console, sim: Simulator) -> None:
    for slot in range(100):
        sim.add_scene(slot, f"Song {slot}")
    with pytest.raises(X32Error, match="All 100 scene slots are in use"):
        scenes.save_scene(console, None, "One too many")


def test_update_copies_the_old_version_to_the_highest_free_slot(console: Console, sim: Simulator) -> None:
    sim.set("/ch/01/mix/fader -5.0")
    sim.add_scene(5, "Show A", "version one")
    sim.add_scene(99, "Occupied")
    sim.set("/ch/01/mix/fader -12.0")
    result = scenes.save_scene(console, 5)
    assert result == {"scene": 5, "name": "Show A", "previous_version_copied_to": 98}
    assert scenes.list_scenes(console)[5] == {"name": "Show A", "notes": "version one"}  # name and notes are kept
    assert scenes.list_scenes(console)[98] == {"name": "Show A", "notes": "version one"}
    assert [c[0] for c in sim.commands] == ["/copy", "/save"]  # the backup comes first
    load(console, 98)
    assert sim.tokens("/ch/01/mix")[1] == "-5.0"  # the backup holds the old mix
    load(console, 5)
    assert sim.tokens("/ch/01/mix")[1] == "-12.0"  # the slot holds the new one


def test_update_with_a_new_name_and_blank_notes(console: Console, sim: Simulator) -> None:
    sim.add_scene(5, "Old", "old notes")
    result = scenes.save_scene(console, 5, "New", "")
    assert result["name"] == "New"
    assert scenes.list_scenes(console)[5] == {"name": "New", "notes": ""}
    assert scenes.list_scenes(console)[99]["name"] == "Old"


def test_quotes_and_control_characters_in_names_are_replaced(console: Console, sim: Simulator) -> None:
    result = scenes.save_scene(console, None, 'He said "hi"\n', 'a\tb "c"')
    assert result["name"] == "He said 'hi'"
    assert scenes.list_scenes(console)[result["scene"]] == {"name": "He said 'hi'", "notes": "a b 'c'"}


def test_backup_scene_copies_an_occupied_slot_only(console: Console, sim: Simulator) -> None:
    with pytest.raises(X32Error, match="Scene 3 is empty"):
        scenes.backup_scene(console, 3)
    sim.add_scene(3, "Three")
    assert scenes.backup_scene(console, 3) == 99
    assert scenes.backup_scene(console, 3) == 98


def test_update_stops_before_saving_when_there_is_no_room_for_a_backup(console: Console, sim: Simulator) -> None:
    for slot in range(100):
        sim.add_scene(slot, f"Song {slot}")
    with pytest.raises(X32Error, match="cannot be backed up"):
        scenes.save_scene(console, 5)
    assert sim.commands == []
    assert scenes.list_scenes(console)[5]["name"] == "Song 5"


def test_a_scene_that_never_appears_is_reported(console: Console, sim: Simulator, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scenes.time, "sleep", lambda _: None)
    monkeypatch.setattr(console, "command", lambda *a, **k: {})
    with pytest.raises(X32Error, match="did not show up as 'Ghost'"):
        scenes.save_scene(console, None, "Ghost")


def test_saving_a_scene_stores_the_whole_mix(console: Console, sim: Simulator) -> None:
    sim.set('/ch/09/config "Vox" 4 GN 9')
    sim.set("/bus/03/mix ON -2.0 OFF +0 OFF -oo")
    sim.set("/config/chlink/5-6 ON")
    sim.set("/ch/05/insert ON POST FX2L")
    saved = sim.dump()
    scenes.save_scene(console, None, "Everything")
    sim.set('/ch/09/config "Other" 1 RD 1')
    sim.set("/config/chlink/5-6 OFF")
    load(console, 1)
    assert {p: t for p, t in sim.dump().items() if not p.startswith("/-show")} == {
        p: t for p, t in saved.items() if not p.startswith("/-show")}


def test_long_and_accented_text_is_fitted_and_reported(console: Console, sim: Simulator) -> None:
    sim.add_scene(22, "Old", "old notes")
    notes = "Escena de navidad arreglada para acústico casa del altísimo"
    result = scenes.save_scene(console, 22, "Acústico Navidad", notes)
    assert scenes.list_scenes(console)[22] == {"name": "Acustico Navidad", "notes": "Escena de navidad arreglada para"}
    assert result["adjusted"]["name"] == {"asked": "Acústico Navidad", "stored": "Acustico Navidad"}
    assert result["adjusted"]["notes"]["asked"] == notes


def test_unusable_name_is_refused_before_anything_is_copied(console: Console, sim: Simulator) -> None:
    sim.add_scene(22, "Old")
    with pytest.raises(X32Error, match="no characters"):
        scenes.save_scene(console, 22, "日本")
    assert sim.commands == []
