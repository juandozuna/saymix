"""Band memory against the simulator: recognising channels, the recipes, taps, buses, memory and undo."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
from simulator import Simulator

from x32_mcp import band
from x32_mcp.console import Console
from x32_mcp.osc import X32Error

# ---- what a channel is -----------------------------------------------------------------------------------------

NAMES = [
    # English and Spanish, accents, case, numbers
    ("Kick", "kick"), ("KICK IN", "kick"), ("KickOut", "kick"), ("Bombo", "kick"), ("BD", "kick"), ("bd1", "kick"),
    ("Bass Drum", "kick"), ("BassDrum 2", "kick"), ("Bajo Bombo", "kick"),
    ("Snare Top", "snare"), ("SN", "snare"), ("SNR 2", "snare"), ("Caja", "snare"), ("Redoblante", "snare"),
    ("Tom 1", "toms"), ("Toms", "toms"), ("Floor", "toms"), ("Tom Bajo", "toms"), ("FloorTom", "toms"),
    ("OH L", "overheads"), ("OHR", "overheads"), ("OH1", "overheads"), ("Overheads", "overheads"),
    ("HiHat", "overheads"), ("Hi Hat", "overheads"), ("Cymbals", "overheads"), ("Platillos", "overheads"),
    ("Congas", "percussion"), ("Perc 2", "percussion"), ("Pad", "percussion"), ("Drum Pad", "percussion"),
    ("SPD", "percussion"), ("Drum Parallel", "percussion"), ("Cajón", "percussion"), ("Percusión", "percussion"),
    ("Bass", "bass"), ("Bajo", "bass"), ("Bajo Eléctrico", "bass"), ("BX 1", "bass"), ("Bass DI", "bass"),
    ("Bass Guitar", "bass"), ("Guitar Bass", "bass"),
    ("Gtr", "guitar"), ("GTR 2", "guitar"), ("EGTR", "guitar"), ("Guitarra", "guitar"), ("AC GTR", "guitar"),
    ("Guitar Amp L", "guitar"), ("Gtr1", "guitar"), ("AC", "guitar"),
    ("Keys", "keys"), ("KEYS L", "keys"), ("PNO", "keys"), ("Piano", "keys"), ("Teclado 2", "keys"),
    ("Teclas", "keys"), ("Synth Bass", "bass"), ("Synth", "keys"),
    ("Vox", "voice"), ("LV", "voice"), ("BGV 1", "voice"), ("Voz", "voice"), ("Voces", "voice"), ("Coro 2", "voice"),
    ("Lead Vocal", "voice"), ("Vocals", "voice"),
    ("Pastor", "speech"), ("MC", "speech"), ("Speaker", "speech"), ("Predicador", "speech"), ("Locutor", "speech"),
    ("Host", "speech"),
    ("Pista 1", "tracks"), ("TRK 1", "tracks"), ("Playback L", "tracks"), ("Loop", "tracks"), ("Track 2", "tracks"),
    ("Sequence", "tracks"), ("Backing Tracks", "tracks"),
    ("Click", "click"), ("Clic", "click"), ("Metrónomo", "click"), ("Metronome", "click"), ("Claqueta", "click"),
    ("Click Track", "click"),
    # not placed: short tokens must not match inside other words
    ("Ohio", None), ("Analog", None), ("Snore", None), ("Acid", None), ("Banana", None), ("Keyboardist's Wife", "keys"),
    ("Ana", None), ("Ch07", None), ("", None), ("Drums", "percussion"), ("DRM PLL", "percussion"), ("Bassoon", None), ("Tombola", None),
    ("Padre", None), ("Hostel", None), ("Caja Fuerte", "snare"),
]


@pytest.mark.parametrize(("name", "instrument"), NAMES)
def test_channel_names_are_recognised(name: str, instrument: str | None) -> None:
    assert band.recognise(name)[0] == instrument


@pytest.mark.parametrize("name", ["Talkback", "TB", "Talk Back", "Crowd L", "Ambiente", "Audience", "Público",
                                  "Stream Return", "Transmisión", "Transmission L", "Crowd Gtr"])
def test_talkback_crowd_and_streams_are_left_alone(name: str) -> None:
    instrument, reason = band.recognise(name)
    assert instrument is None and reason


def test_the_musicians_own_name_is_not_read_as_an_instrument() -> None:
    assert band.recognise("Tom Vox", ("tom",))[0] == "voice"
    assert band.recognise("Tom", ("tom",))[0] is None
    assert band.recognise("Tom")[0] == "toms"


# ---- helpers ---------------------------------------------------------------------------------------------------


@pytest.fixture
def tools(console: Console) -> dict[str, Any]:
    class Collect:
        def __init__(self) -> None:
            self.found: dict[str, Any] = {}

        def tool(self, **_: Any) -> Any:
            return lambda f: self.found.setdefault(f.__name__, f)

    collect = Collect()
    for name in ("band", "reorder", "mixing", "overview"):
        import_module(f"x32_mcp.tools.{name}").register(collect, console)
    return collect.found


def channels(sim: Simulator, layout: dict[int, str], fader: float | dict[int, float] = -10.0, on: bool = True) -> None:
    for n, name in layout.items():
        level = fader.get(n, -10.0) if isinstance(fader, dict) else fader
        sim.set(f'/ch/{n:02d}/config/name "{name}"')
        sim.set(f"/ch/{n:02d}/mix/fader {level}")
        sim.set(f"/ch/{n:02d}/mix/on {'ON' if on else 'OFF'}")


def bus(sim: Simulator, n: int, name: str | None = None, fader: float = 0.0) -> None:
    if name:
        sim.set(f'/bus/{n:02d}/config/name "{name}"')
    sim.set(f"/bus/{n:02d}/mix/fader {fader}")
    sim.set(f"/bus/{n:02d}/mix/on ON")


def send(sim: Simulator, ch: int, b: int) -> float:
    token = sim.tokens(f"/ch/{ch:02d}/mix/{b:02d}")
    return float("-inf") if token[1] == "-oo" else float(token[1])


def rows(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in result["rows"]}


# The owner's recipes written out again, so a typo in RECIPES shows up here. None = off.
EXPECTED: dict[str, dict[str, float | None]] = {
    "guitarist": {"own": 5, "guitar": -5, "keys": -3, "voice": -4, "bass": -4, "kick": -8, "snare": -8, "toms": -10,
                  "overheads": -5, "percussion": -10, "tracks": -6, "speech": -10},
    "singer": {"own": 6, "guitar": -6, "keys": -2, "voice": -4, "bass": -8, "kick": -9, "snare": -9, "toms": -12,
               "overheads": -12, "percussion": -12, "tracks": -6, "speech": -10},
    "drummer": {"own": 3, "guitar": -8, "keys": -6, "voice": -5, "bass": 0, "kick": 3, "snare": 3, "toms": 3,
                "overheads": 3, "percussion": -6, "tracks": -4, "speech": -10},
    "bassist": {"own": 5, "guitar": -6, "keys": -4, "voice": -5, "kick": -2, "snare": -2, "toms": -8,
                "overheads": -8, "percussion": -8, "tracks": -5, "speech": -10, "bass": -6},
    "keys": {"own": 5, "guitar": -6, "voice": -4, "bass": -4, "kick": -8, "snare": -8, "toms": -10,
             "overheads": -10, "percussion": -10, "tracks": -5, "speech": -10, "keys": -6},
    "speaker": {"own": 3, "tracks": -10, "keys": -10},
}
CLICK = {"guitarist": -8, "singer": -12, "drummer": 0, "bassist": -8, "keys": -8, "speaker": None}
BAND = {1: "Kick", 2: "Snare", 3: "Toms", 4: "OH", 5: "Congas", 6: "Pista", 7: "Click", 8: "Pastor", 9: "Gtr Leo",
        10: "Keys", 11: "Vox Leo", 12: "Bass", 13: "Gtr 2", 14: "Keys 2", 15: "Talkback"}
OWN = {"guitarist": "ch 9", "singer": "ch 11", "bassist": "ch 12", "keys": "ch 10", "speaker": "ch 8", "drummer": None}
INSTRUMENT = {1: "kick", 2: "snare", 3: "toms", 4: "overheads", 5: "percussion", 6: "tracks", 8: "speech",
              9: "guitar", 10: "keys", 11: "voice", 12: "bass", 13: "guitar", 14: "keys"}


@pytest.mark.parametrize("player", list(EXPECTED))
def test_each_recipe_gives_the_levels_the_owner_approved(tools, sim: Simulator, player: str) -> None:
    channels(sim, BAND, fader=-10.0)
    bus(sim, 3, "Ana")
    own = [OWN[player]] if OWN[player] else None
    result = tools["x32_in_ears"]("Ana", player, own=own)
    assert result["write"]["problems"] == []
    recipe = EXPECTED[player]
    own_send = None
    for n, instrument in INSTRUMENT.items():
        is_own = OWN[player] == f"ch {n}" or (player == "drummer" and instrument in band.DRUMS)
        want = recipe["own"] if is_own else recipe.get(instrument)
        if is_own:
            own_send = -10 + want if own_send is None else max(own_send, -10 + want)
        got = send(sim, n, 3)
        assert got == (float("-inf") if want is None else -10 + want), (player, n, instrument)
        assert rows(result)[BAND[n]]["own"] == is_own
    click = send(sim, 7, 3)
    if CLICK[player] is None:
        assert click == float("-inf")
    else:
        assert click == own_send + CLICK[player]
        assert click <= own_send
    assert send(sim, 15, 3) == float("-inf")  # talkback is never touched
    assert [u["name"] for u in result["untouched"] if u["name"]] == ["Talkback"]
    assert sim.tokens("/ch/15/mix/03") == ["OFF", "-oo", "+0", "POST", "0"]


def test_the_recipes_are_complete_and_say_which_are_tested() -> None:
    assert set(band.RECIPES) == set(band.PLAYERS)
    assert "UNTESTED" in Path(band.__file__).read_text()


# ---- taps and neighbours ---------------------------------------------------------------------------------------


def outside(before: dict[str, list[str]], after: dict[str, list[str]], allowed: tuple[str, ...]) -> list[str]:
    return [p for p in before if before[p] != after[p] and not p.startswith(allowed)]


def test_pre_is_set_and_the_send_equals_the_offset_when_the_tap_may_change(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    before = sim.dump()
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[:2] == ["ON", "-1.0"]  # -6 main + 5
    assert sim.tokens("/ch/01/mix/03")[3] == "PRE"
    assert sim.tokens("/ch/02/mix/03")[:2] == ["ON", "-14.0"]  # -6 - 8
    assert rows(result)["Gtr Ana"]["tap"] == "PRE (was POST)"
    assert not outside(before, sim.dump(), ("/ch/01/mix/03", "/ch/02/mix/03")), "only the two sends moved"
    assert sim.tokens("/ch/01/mix/03")[2] == before["/ch/01/mix/03"][2], "pan is never changed"


def test_a_shared_tap_is_not_changed_when_the_neighbour_bus_is_in_use(tools, sim: Simulator) -> None:
    """Bus 4 belongs to someone else and ch 2 sends to it: ch 2 keeps its POST tap and follows the main fader."""
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    sim.set("/ch/02/mix/04/on ON")
    sim.set("/ch/02/mix/04/level -12.0")
    before = sim.dump()
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[3] == "PRE"
    assert sim.tokens("/ch/02/mix/03")[3] == "POST", "tap kept: it is shared with bus 4"
    assert sim.tokens("/ch/02/mix/03")[:2] == ["ON", "-8.0"]  # POST adds the fader: heard -6 - 8 = -14
    assert any("Kick" in w and "main fader" in w for w in result["warnings"])
    assert not outside(before, sim.dump(), ("/ch/01/mix/03", "/ch/02/mix/03"))
    assert sim.tokens("/ch/02/mix/04") == before["/ch/02/mix/04"], "the neighbour bus is untouched"


def test_an_even_bus_writes_its_tap_on_the_odd_bus_and_leaves_the_neighbour_alone(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana"}, fader=-6.0)
    bus(sim, 4, "Ana")
    sim.set("/ch/01/mix/03/level -20.0")  # neighbour bus 3 has a send that is on -oo? no: on and audible
    sim.set("/ch/01/mix/03/on OFF")  # off, so the tap may change
    before = sim.dump()
    tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[3] == "PRE"
    after = sim.dump()
    assert after["/ch/01/mix/03"][:3] == before["/ch/01/mix/03"][:3], "level, on and pan of bus 3 untouched"
    assert sim.tokens("/ch/01/mix/04")[:2] == ["ON", "-1.0"]
    assert not outside(before, after, ("/ch/01/mix/03", "/ch/01/mix/04"))


def test_other_taps_are_treated_as_pre_and_reported(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Snare"}, fader=-6.0)
    bus(sim, 3, "Ana")
    sim.set("/ch/01/mix/03/type EQ->")
    sim.set("/ch/02/mix/04/on ON")
    sim.set("/ch/02/mix/04/level -9.0")
    sim.set("/ch/02/mix/03/type GRP")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[3] == "EQ->" and sim.tokens("/ch/01/mix/03")[1] == "-1.0"
    assert sim.tokens("/ch/02/mix/03")[3] == "GRP" and sim.tokens("/ch/02/mix/03")[1] == "-14.0"
    assert sim.tokens("/ch/03/mix/03")[3] == "PRE"
    assert rows(result)["Gtr Ana"]["tap"] == "EQ->" and any("bus setting" in w for w in result["warnings"])


def test_a_parked_channel_stays_out_of_the_ears(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Snare", 4: "Vox 1"}, fader={1: -6.0, 2: -6.0, 3: -50.0, 4: -90.0})
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert send(sim, 2, 3) == -14.0 and send(sim, 3, 3) == send(sim, 4, 3) == float("-inf")
    assert {u["name"] for u in result["untouched"] if "fader is down" in u["reason"]} == {"Snare", "Vox 1"}


def test_the_click_is_sent_even_though_it_is_not_in_the_main_mix(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Click"}, fader={1: -6.0, 2: -6.0, 3: -90.0})
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    assert send(sim, 3, 3) == send(sim, 1, 3) - 8


def test_an_overall_level_change_is_one_remark() -> None:
    entries = [{"name": n, "instrument": n, "own": False, "offset": band.RECIPES["guitarist"][n] - 3 + (4 if n == "keys" else 0)}
               for n in ("keys", "voice", "bass", "kick", "snare")]
    assert band.describe_differences("guitarist", entries) == [
        "the whole mix 3 dB quieter than the recipe; besides that:", "keys 4 dB louder than the recipe"]


def test_a_channel_without_input_is_left_alone(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "VOX 4"}, fader=-6.0)
    sim.set("/ch/03/config/source 0")
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert send(sim, 3, 3) == float("-inf")
    assert any(u["name"] == "VOX 4" and "no input" in u["reason"] for u in result["untouched"])


def test_channels_named_after_remembered_musicians_are_recognised(tools, sim: Simulator) -> None:
    channels(sim, {1: "Ana", 2: "Leo", 3: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    bus(sim, 5, "Leo")
    assert "Leo" not in rows(tools["x32_in_ears"]("Ana", "singer"))
    tools["x32_in_ears"]("Leo", "guitarist")
    tools["x32_remember_musician"]("Leo", "guitarist")
    assert rows(tools["x32_in_ears"]("Ana", "singer"))["Leo"]["instrument"] == "guitar"


def test_a_post_send_of_the_own_channel_with_its_fader_down_is_reported_not_written(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass"}, fader={1: -90.0, 2: -6.0, 3: -6.0})
    bus(sim, 3, "Ana")
    sim.set("/ch/01/mix/04/on ON")
    sim.set("/ch/01/mix/04/level -9.0")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[:2] == ["OFF", "-oo"]
    assert any("Gtr Ana" in w and "fader is down" in w for w in result["warnings"])


def test_a_low_own_channel_with_a_post_send_is_capped_and_reported(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass"}, fader={1: -50.0, 2: -6.0, 3: -6.0})
    bus(sim, 3, "Ana")
    sim.set("/ch/01/mix/04/on ON")
    sim.set("/ch/01/mix/04/level -9.0")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert sim.tokens("/ch/01/mix/03")[1] == "+10.0"
    assert any("capped" in w for w in result["warnings"])


# ---- buses -----------------------------------------------------------------------------------------------------


def test_a_stereo_pair_of_channels_is_3_db_lower_into_a_mono_bus_only(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 3: "Keys L", 4: "Keys R"}, fader=-6.0)
    sim.set("/config/chlink/3-4 ON")
    bus(sim, 5, "Ana")
    bus(sim, 7, "Leo L")
    bus(sim, 8, "Leo R")
    tools["x32_in_ears"]("Ana", "guitarist", own=["ch 1"])
    mono = [send(sim, n, 5) for n in (3, 4)]
    assert mono == [-6 - 3 - 3.0] * 2  # -6 main, keys -3, pair -3
    tools["x32_in_ears"]("Leo", "guitarist", own=["ch 1"])
    assert [send(sim, n, b) for n in (3, 4) for b in (7, 8)] == [-9.0] * 4
    assert sim.tokens("/ch/03/mix/07")[2] == "-100" and sim.tokens("/ch/04/mix/07")[2] == "+100", "pan untouched"


def test_a_linked_bus_pair_is_found_from_one_bus_and_both_sends_are_written(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    sim.set("/config/buslink/3-4 ON")
    bus(sim, 3, "Ana")
    bus(sim, 4, "Ana")
    before = sim.dump()
    result = tools["x32_in_ears"]("Ana", "guitarist", bus="bus 3")
    assert len(result["buses"]) == 2
    for b in (3, 4):
        assert [sim.tokens(f"/ch/01/mix/{b:02d}")[:2], sim.tokens(f"/ch/02/mix/{b:02d}")[:2]] == \
               [["ON", "-1.0"], ["ON", "-14.0"]]
    assert sim.tokens("/ch/01/mix/03")[3] == "PRE" and sim.tokens("/ch/02/mix/03")[3] == "PRE"
    assert not outside(before, sim.dump(), ("/ch/01/mix/03", "/ch/01/mix/04", "/ch/02/mix/03", "/ch/02/mix/04"))
    assert tools["x32_in_ears"]("Ana", "guitarist", bus="bus 4")["write"]["changed"] is False


def test_buses_are_found_by_name_and_ambiguity_lists_the_names(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana"}, fader=-6.0)
    bus(sim, 5, "Ana L")
    bus(sim, 6, "Ana R")
    assert tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)["buses"] == ["bus 5 (Ana L)", "bus 6 (Ana R)"]
    with pytest.raises(X32Error, match=r"bus 5 'Ana L'.*bus 6 'Ana R'"):
        tools["x32_in_ears"]("Leo", "guitarist", own=["ch 1"])
    bus(sim, 9, "Ana")
    with pytest.raises(X32Error, match="Which bus is Ana"):
        tools["x32_in_ears"]("Ana", "guitarist")


def test_bus_warnings_muted_or_down(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana"}, fader=-6.0)
    bus(sim, 3, "Ana", fader=-60.0)
    sim.set("/bus/03/mix/on OFF")
    warnings = tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)["warnings"]
    assert any("muted" in w for w in warnings) and any("fader" in w and "-60" in w for w in warnings)


# ---- the level maths -------------------------------------------------------------------------------------------


def test_dcas_add_to_the_main_level(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    sim.set("/dca/1/fader -4.0")
    sim.set("/ch/02/grp/dca %00000001")
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    assert send(sim, 2, 3) == -6 - 4 - 8  # main level -10, kick -8


def test_without_a_main_mix_every_channel_counts_as_minus_10(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass", 4: "Pista"}, fader=-70.0)
    sim.set("/ch/03/mix/fader -20.0")
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert result["basis"]["mode"].startswith("fixed -10")
    assert [send(sim, n, 3) for n in (1, 2, 3, 4)] == [-5.0, -18.0, -14.0, -16.0]


def test_a_quiet_own_channel_uses_the_median_of_those_in_the_mix(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass", 4: "Pista"}, fader={1: -60, 2: -8, 3: -12, 4: -6})
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert result["basis"]["median_above_-40_dB"] == -8.0
    assert send(sim, 1, 3) == -8 + 5


def test_the_loudest_send_never_goes_above_zero(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass"}, fader=0.0)
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert [send(sim, n, 3) for n in (1, 2, 3)] == [0.0, -13.0, -9.0]  # +5, -8, -4 lowered 5 dB
    assert result["ceiling_shift_db"] == 5.0
    assert any("lowered 5.0 dB" in w for w in result["warnings"])


def test_sends_are_rounded_to_half_a_db() -> None:
    assert [band.step(x) for x in (-4.74, -4.76, -0.26, -0.24, 0.0)] == [-4.5, -5.0, -0.5, -0.0, 0.0]


def test_the_click_is_never_louder_than_the_own_channels(tools, sim: Simulator, console: Console) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Click"}, fader=-6.0)
    bus(sim, 3, "Ana")
    bus(sim, 5, "Leo")
    tools["x32_in_ears"]("Ana", "guitarist")
    assert send(sim, 2, 3) == send(sim, 1, 3) - 8
    sim.set("/ch/02/mix/05/on ON")  # Leo likes the click louder than the guitar
    sim.set("/ch/02/mix/05/level -2.0")
    sim.set("/ch/01/mix/05/on ON")
    sim.set("/ch/01/mix/05/level -5.0")
    tools["x32_remember_musician"]("Leo", "guitarist", own=["ch 1"])
    tools["x32_in_ears"]("Leo", bus="bus 5")
    assert send(sim, 2, 5) <= send(sim, 1, 5)
    entry = json.loads((console.data_dir / "musicians.json").read_text())["musicians"]["leo"]
    assert next(s for s in entry["sources"] if s["instrument"] == "click")["rel_own"] == 3.0



# ---- writing ---------------------------------------------------------------------------------------------------


def test_undo_restores_everything_and_dry_run_writes_nothing(tools, sim: Simulator, console: Console) -> None:
    channels(sim, BAND, fader=-8.0)
    bus(sim, 3, "Ana")
    start, writes = console.take_state(), len(sim.writes)
    dry = tools["x32_in_ears"]("Ana", "guitarist", own=["ch 9"], dry_run=True)
    assert dry["dry_run"] and dry["write"]["changed"] is False
    assert len(sim.writes) == writes and console.take_state() == start
    done = tools["x32_in_ears"]("Ana", "guitarist", own=["ch 9"])
    assert done["write"]["change_id"] and console.take_state() != start
    tools["x32_undo"]()
    assert console.take_state() == start


def test_only_what_differs_is_written_and_a_repeat_writes_nothing(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    sim.writes.clear()
    again = tools["x32_in_ears"]("Ana", "guitarist")
    assert again["write"]["changed"] is False and not sim.writes


def test_lowers_are_written_before_raises(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    for n in (1, 2):
        sim.set(f"/ch/{n:02d}/mix/03/type PRE")
        sim.set(f"/ch/{n:02d}/mix/03/on ON")
    sim.set("/ch/01/mix/03/level -20.0")  # will go up
    sim.set("/ch/02/mix/03/level 0.0")  # will go down
    sim.writes.clear()
    tools["x32_in_ears"]("Ana", "guitarist")
    assert [w.split()[0] for w in sim.writes][:2] == ["/ch/02/mix/03/level", "/ch/01/mix/03/level"]


def test_warnings_for_muted_channels_big_raises_and_a_missing_click(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick"}, fader=-6.0)
    sim.set("/ch/02/mix/on OFF")
    bus(sim, 3, "Ana")
    for n in (1, 2):
        sim.set(f"/ch/{n:02d}/mix/03/type PRE")
        sim.set(f"/ch/{n:02d}/mix/03/on ON")
        sim.set(f"/ch/{n:02d}/mix/03/level -30.0")
    warnings = tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)["warnings"]
    assert any("Kick" in w and "muted" in w for w in warnings)
    assert any("Gtr Ana" in w and "goes up" in w for w in warnings)
    assert any("No click" in w for w in warnings)


def test_names_can_be_stated_and_corrected(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Fernando", 4: "Ch04", 5: "Stream Rtn"}, fader=-6.0)
    bus(sim, 3, "Ana")
    result = tools["x32_in_ears"]("Ana", "guitarist", instruments={"ch 3": "speech", "ch 2": "ignore", "ch 5": "voice"},
                                  dry_run=True)
    assert rows(result)["Fernando"]["instrument"] == "speech" and rows(result)["Stream Rtn"]["instrument"] == "voice"
    assert "Kick" not in rows(result) and "Kick" in [u["name"] for u in result["untouched"]]
    assert any(u["name"] == "Ch04" or "ch 4" in u["channel"] for u in result["untouched"])
    with pytest.raises(X32Error, match="not an instrument"):
        tools["x32_in_ears"]("Ana", "guitarist", instruments={"ch 3": "banjo"})


def test_unplaced_channels_that_send_to_the_bus_are_pointed_out(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Mystery"}, fader=-6.0)
    bus(sim, 3, "Ana")
    sim.set("/ch/02/mix/03/on ON")
    sim.set("/ch/02/mix/03/level -5.0")
    result = tools["x32_in_ears"]("Ana", "guitarist")
    assert "sending -5.0 dB" in next(u for u in result["untouched"] if u["name"] == "Mystery")["reason"]
    assert send(sim, 2, 3) == -5.0


def test_own_channels_are_asked_for_when_unclear(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Leo", 2: "Gtr Fran", 3: "Kick"}, fader=-6.0)
    bus(sim, 3, "Ana")
    with pytest.raises(X32Error, match=r"Which channels are Ana's own.*own=\['ch 5'"):
        tools["x32_in_ears"]("Ana", "guitarist")
    assert not [w for w in sim.writes if "/mix/03" in w]
    assert tools["x32_in_ears"]("Ana", "guitarist", own=["ch 2"], dry_run=True)["rows"][1]["own"] is True


def test_the_only_channel_of_the_instrument_is_the_own_one_and_a_name_wins(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Leo", 2: "Kick", 3: "Ana"}, fader=-6.0)
    bus(sim, 3, "Ana")
    assert [r["own"] for r in tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)["rows"]] == [False, False, True]
    assert [r["instrument"] for r in tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)["rows"]][2] == "guitar"
    assert [r["own"] for r in tools["x32_in_ears"]("Leo", "guitarist", bus="bus 3", dry_run=True)["rows"]] == \
        [True, False]


# ---- memory ----------------------------------------------------------------------------------------------------


def band_desk(sim: Simulator) -> None:
    channels(sim, {1: "Kick", 2: "Snare", 3: "Bass", 4: "Gtr Ana", 5: "Keys", 6: "Vox Leo", 7: "Click", 8: "Pista"},
             fader={1: -8, 2: -9, 3: -7, 4: -6, 5: -10, 6: -5, 7: -20, 8: -12})


def levels(sim: Simulator, b: int, order: list[str]) -> dict[str, float]:
    return {sim.tokens(f"/ch/{n:02d}/config")[0].strip('"'): send(sim, n, b) for n in range(1, 17)
            if sim.tokens(f"/ch/{n:02d}/config")[0].strip('"') in order}


def test_remember_then_reorder_then_another_bus_gives_the_same_relative_mix(tools, sim: Simulator, console: Console) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    for n, level in ((5, -1.0), (1, "-oo"), (6, -9.0)):  # Ana's own taste: keys louder, no kick, less of Leo
        sim.set(f"/ch/{n:02d}/mix/03/level {level}")
    mine = levels(sim, 3, ["Kick", "Snare", "Bass", "Gtr Ana", "Keys", "Vox Leo", "Click", "Pista"])
    saved = tools["x32_remember_musician"]("Ana", "guitarist")
    assert saved["saved"]["channels"] == 8
    said = " ".join(saved["differences_from_recipe"])
    assert "keys" in said and "louder than the recipe" in said and "kick is off" in said
    # the show changes: channels move, Ana gets another bus
    sim.set('/bus/03/config/name "Bus03"')
    bus(sim, 7, "Ana")
    tools["x32_move_strips"](strips=["ch 4"], to=1)
    tools["x32_swap_strips"](a="ch 6", b="ch 12")
    names = [sim.tokens(f"/ch/{n:02d}/config")[0].strip('"') for n in range(1, 17)]
    assert names.index("Gtr Ana") == 0 and names.index("Vox Leo") == 11
    result = tools["x32_in_ears"]("Ana")
    assert result["source"] == "memory" and result["buses"] == ["bus 7 (Ana)"]
    now = levels(sim, 7, list(mine))
    assert set(now) == set(mine)
    for name, level in mine.items():
        assert now[name] == level, name  # same faders, so the same sends, to the half dB
    assert sim.tokens("/ch/01/mix/07")[3] == "PRE"


def test_memory_matches_by_name_then_by_instrument_then_the_recipe(tools, sim: Simulator) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    sim.set("/ch/05/mix/03/level -2.0")  # keys: recipe is -13 here (main -10, -3)
    sim.set("/ch/06/mix/03/level -4.0")  # voice
    tools["x32_remember_musician"]("Ana", "guitarist")
    # a new show: other names for the same instruments, a new instrument, and a second singer
    channels(sim, {1: "Piano", 2: "Kick", 3: "Voz Leo", 4: "Voz Fran", 5: "Gtr Ana", 6: "Congas", 7: "Bajo"}, fader=-10.0)
    for n in (8, 9, 10):
        sim.set(f'/ch/{n:02d}/config/name "Ch{n:02d}"')
    bus(sim, 5, "Ana")
    result = rows(tools["x32_in_ears"]("Ana", dry_run=True))
    assert result["Piano"]["from"].startswith("memory (same instrument")  # keys by instrument
    assert result["Voz Leo"]["from"].startswith("memory (same instrument")
    assert result["Gtr Ana"]["from"].startswith("memory (same channel")
    assert result["Congas"]["from"] == "recipe"  # never remembered: percussion was not in that show
    assert result["Voz Leo"]["after"] == result["Voz Fran"]["after"]
    assert tools["x32_in_ears"]("Ana", fresh=True, player="guitarist", dry_run=True)["source"] == "recipe"
    with pytest.raises(X32Error, match="player"):
        tools["x32_in_ears"]("Nobody", dry_run=True)


def test_names_match_without_accents_or_case(tools, sim: Simulator) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    tools["x32_remember_musician"]("Ana", "guitarist")
    assert tools["x32_in_ears"]("ANÁ", dry_run=True)["source"] == "memory"
    assert [m["name"] for m in tools["x32_musicians"]()["musicians"]] == ["Ana"]


def test_musicians_lists_and_forgets(tools, sim: Simulator) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    assert tools["x32_musicians"]()["musicians"] == []
    tools["x32_in_ears"]("Ana", "guitarist")
    tools["x32_remember_musician"]("Ana", "guitarist")
    listing = tools["x32_musicians"]()["musicians"][0]
    assert listing["player"] == "guitarist" and listing["channels"] == 8 and listing["saved"]
    assert tools["x32_musicians"](forget="ana")["forgotten"] == "Ana"
    assert tools["x32_musicians"]()["musicians"] == []
    with pytest.raises(X32Error, match="not remembered"):
        tools["x32_musicians"](forget="Ana")


def test_remembering_a_silent_bus_is_refused(tools, sim: Simulator) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    with pytest.raises(X32Error, match="nothing to remember"):
        tools["x32_remember_musician"]("Ana", "guitarist")


def test_a_pair_into_a_mono_bus_transfers_to_a_stereo_bus(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 3: "Keys L", 4: "Keys R"}, fader=-6.0)
    sim.set("/config/chlink/3-4 ON")
    bus(sim, 5, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist", own=["ch 1"])
    tools["x32_remember_musician"]("Ana", "guitarist", own=["ch 1"])
    bus(sim, 7, "Ana L")
    bus(sim, 8, "Ana R")
    sim.set('/bus/05/config/name "Old"')
    tools["x32_in_ears"]("Ana", own=["ch 1"])
    assert [send(sim, n, 7) for n in (3, 4)] == [-9.0, -9.0]  # no 3 dB loss on a stereo bus


def test_memory_without_a_main_mix_round_trips_exactly(tools, sim: Simulator) -> None:
    channels(sim, {1: "Gtr Ana", 2: "Kick", 3: "Bass"}, fader=-80.0)
    bus(sim, 3, "Ana")
    first = tools["x32_in_ears"]("Ana", "guitarist")
    assert first["basis"]["mode"].startswith("fixed")
    mine = [send(sim, n, 3) for n in (1, 2, 3)]
    tools["x32_remember_musician"]("Ana", "guitarist")
    sim.set('/bus/03/config/name "Old"')
    bus(sim, 9, "Ana")
    tools["x32_in_ears"]("Ana")
    assert [send(sim, n, 9) for n in (1, 2, 3)] == mine == [-5.0, -18.0, -14.0]


# ---- the file --------------------------------------------------------------------------------------------------


def test_a_damaged_file_is_an_error_and_is_never_overwritten(tools, sim: Simulator, console: Console) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    tools["x32_in_ears"]("Ana", "guitarist")
    path = console.data_dir / "musicians.json"
    for junk in ("{not json", '{"musicians": []}', '{"musicians": {"ana": {"player": "guitarist"}}}', ""):
        path.write_text(junk)
        with pytest.raises(X32Error, match="damaged"):
            tools["x32_remember_musician"]("Ana", "guitarist")
        with pytest.raises(X32Error, match="damaged"):
            tools["x32_in_ears"]("Ana", "guitarist", dry_run=True)
        with pytest.raises(X32Error, match="damaged"):
            tools["x32_musicians"]()
        assert path.read_text() == junk
    assert tools["x32_in_ears"]("Ana", "guitarist", fresh=True, dry_run=True)["source"] == "recipe"


def test_a_missing_file_is_an_empty_memory_and_saves_are_atomic(tools, sim: Simulator, console: Console) -> None:
    band_desk(sim)
    bus(sim, 3, "Ana")
    path = console.data_dir / "musicians.json"
    assert not path.exists() and tools["x32_musicians"]()["musicians"] == []
    tools["x32_in_ears"]("Ana", "guitarist")
    tools["x32_remember_musician"]("Ana", "guitarist")
    assert json.loads(path.read_text())["musicians"]["ana"]["player"] == "guitarist"
    assert [p.name for p in console.data_dir.iterdir() if p.suffix == ".tmp" or p.name.startswith(".musicians")] == []


# ---- a whole desk ----------------------------------------------------------------------------------------------

SUNDAY = {  # a 32-channel church band, named the way people do
    1: "Bombo", 2: "Caja", 3: "Hi Hat", 4: "Tom 1", 5: "Tom 2", 6: "Floor", 7: "OH L", 8: "OH R", 9: "Bajo DI",
    10: "Bajo Amp", 11: "Gtr Leo", 12: "Gtr Fran", 13: "Keys L", 14: "Keys R", 15: "Piano", 16: "Ana Vox",
    17: "Voz Leo", 18: "Coro 1", 19: "Coro 2", 20: "Coro 3", 21: "Pastor", 22: "Pista L", 23: "Pista R",
    24: "Click", 25: "Congas", 26: "Cajon", 27: "Talkback", 28: "Ambiente L", 29: "Ambiente R", 30: "Stream L",
    31: "Stream R", 32: "Ch32",
}
SUNDAY_FADERS = {1: -4, 2: -5, 3: -14, 4: -9, 5: -9, 6: -9, 7: -10, 8: -10, 9: -6, 10: -8, 11: -6, 12: -7, 13: -8, 14: -8,
                 15: -10, 16: -2, 17: -3, 18: -8, 19: -8, 20: -8, 21: -90, 22: -9, 23: -9, 24: -90, 25: -12, 26: -12,
                 27: -90, 28: -25, 29: -25, 30: -90, 31: -90, 32: -90}


def test_a_whole_church_band(tools, sim: Simulator) -> None:
    channels(sim, SUNDAY, fader=SUNDAY_FADERS)
    for n in (13, 22):
        sim.set(f"/config/chlink/{n}-{n + 1} ON")
    sim.set("/ch/21/mix/on OFF")
    bus(sim, 11, "Ana L")
    bus(sim, 12, "Ana R")
    bus(sim, 13, "Leo")
    result = tools["x32_in_ears"]("Ana", "singer", dry_run=True)
    got = rows(result)
    names = {u["name"] for u in result["untouched"]}
    assert "Talkback" in names and "Ambiente L" in names and "Stream L" in names and "Ch32" not in names
    assert got["Ana Vox"]["own"] and got["Voz Leo"]["instrument"] == "voice" and not got["Voz Leo"]["own"]
    assert "Pastor" in names and result["basis"]["mode"] == "main mix"  # parked: fader down and muted
    assert result["write"]["changed"] is False
    done = tools["x32_in_ears"]("Ana", "singer")
    assert done["write"]["problems"] == []
    sends = {n: send(sim, n, 11) for n in range(1, 33)}
    assert max(v for v in sends.values()) <= 0
    assert sends[16] > sends[17] > -90  # her own voice is the loudest thing she hears
    assert sends[16] == max(sends.values())
    assert sends[27] == sends[28] == sends[30] == float("-inf")
    assert sends[24] == sends[16] - 12  # the click sits well under her own voice


def test_every_drum_is_the_drummers_own_and_the_click_follows_the_loudest(tools, sim: Simulator) -> None:
    channels(sim, {1: "Bombo", 2: "Caja", 3: "OH L", 4: "Click", 5: "Gtr Leo", 6: "Gtr Fran"}, fader={1: -4, 2: -6, 3: -12})
    bus(sim, 3, "Fran")
    result = rows(tools["x32_in_ears"]("Fran", "drummer", dry_run=True))
    assert [result[n]["own"] for n in ("Bombo", "Caja", "OH L", "Gtr Fran", "Gtr Leo")] == [True, True, True, True, False]
    tools["x32_in_ears"]("Fran", "drummer")
    assert send(sim, 4, 3) == send(sim, 1, 3), "click as loud as the loudest own channel, no louder"
