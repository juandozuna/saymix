"""The desk itself: solo, monitoring, talkback, oscillator, recorders, screen, user assign section, preferences."""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal

from pydantic import Field

from ..console import Console
from ..osc import X32Error
from ..strips import parse_strip
from ..values import COLORS, db_token, parse_line, quote, unquote
from .overview import bits_to_list, list_to_bits, value_of

SCREENS = ("HOME", "METERS", "ROUTING", "SETUP", "LIBRARY", "EFFECTS", "MONITOR", "USB", "SCENES", "ASSIGN")
SCREEN_PAGE_NODE = {"HOME": "CHAN", "METERS": "METER", "ROUTING": "ROUTE", "SETUP": "SETUP", "LIBRARY": "LIB",
                    "EFFECTS": "FX", "MONITOR": "MON", "USB": "USB", "SCENES": "SCENE", "ASSIGN": "ASSIGN"}
PAGES = {
    "HOME": ("HOME", "CONFIG", "GATE", "DYN", "EQ", "SENDS", "MAIN"),
    "METERS": ("CHANNEL", "MIXBUS", "AUXFX", "INOUT", "RTA", "AUTOMIX"),
    "ROUTING": ("HOME", "AES50A", "AES50B", "CARDOUT", "XLROUT", "ANAOUT", "AUXOUT", "P16OUT", "USER"),
    "SETUP": ("GLOBAL", "CONFIG", "REMOTE", "NETWORK", "NAMES", "PREAMPS", "CARD"),
    "LIBRARY": ("CHANNEL", "EFFECTS", "ROUTING", "MONITOR"),
    "EFFECTS": ("HOME", *(f"FX{i}" for i in range(1, 9))),
    "MONITOR": ("MONITOR", "TALKA", "TALKB", "OSC"),
    "USB": ("HOME", "CONFIG"),
    "SCENES": ("CUES", "SCENES", "SNIPPETS", "PARAMSAFE", "CHANSAFE", "MIDI"),
    "ASSIGN": ("HOME", "SETA", "SETB", "SETC"),
}
CHANNEL_BANKS = ("CH1-16", "CH17-32", "AUX_FX", "BUSES")
GROUP_BANKS = ("DCA1-8", "BUS1-8", "BUS9-16", "MATRIX_MAIN")
MONITOR_FIELDS = ("level", "source", "sourcetrim", "chmode", "busmode", "dcamode", "exclusive", "followsel",
                  "followsolo", "dimatt", "dim", "mono", "delay", "delaytime", "masterctrl", "mute", "dimpfl")
OSC_DESTS = [*(f"bus {i}" for i in range(1, 17)), "L", "R", "L+R", "mono", *(f"mtx {i}" for i in range(1, 7))]
PREFS = {  # name -> (leaf, kind); kinds: bool, number (lo, hi), choice, text
    "brightness": ("bright", (10, 100)), "lcd_contrast": ("lcdcont", (0, 100)), "led_brightness": ("ledbright", (10, 100)),
    "lamp_brightness": ("lamp", (10, 100)), "lamp_on": ("lampon", "bool"), "confirm_general": ("confirm_general", "bool"),
    "confirm_overwrite": ("confirm_overwrite", "bool"), "confirm_scene_load": ("confirm_sceneload", "bool"),
    "return_to_last": ("viewrtn", "bool"), "select_follows_bank": ("selfollowsbank", "bool"),
    "scene_go_next": ("scene_advance", "bool"), "safe_main_levels": ("safe_masterlevels", "bool"),
    "auto_select": ("autosel", "bool"), "show_control": ("show_control", ("CUES", "SCENES", "SNIPPETS")),
    "clock_mode": ("clockmode", ("24h", "12h")), "hard_mutes": ("hardmute", "bool"), "dca_mute": ("dcamute", "bool"),
    "mute_led_mode": ("invertmutes", ("NORM", "INV")), "device_name": ("name", "text"),
    "recorder": ("rec_control", ("USB", "XLIVE")),
}  # fmt: skip
PREFS_ORDER = ("style", "bright", "lcdcont", "ledbright", "lamp", "lampon", "clockrate", "clocksource",
               "confirm_general", "confirm_overwrite", "confirm_sceneload", "viewrtn", "selfollowsbank", "scene_advance",
               "safe_masterlevels", "haflags", "autosel", "show_control", "clockmode", "hardmute", "dcamute",
               "invertmutes", "name", "rec_control", "fastFaders", "version")
PREFS_HELP = "; ".join(
    f"{k} ({'on/off' if v == 'bool' else 'text' if v == 'text' else '/'.join(v) if isinstance(v[0], str) else f'{v[0]}-{v[1]}'})"
    for k, (_, v) in PREFS.items())
PAGE_TARGETS = ("channel", "meters", "routing", "setup", "library", "effects", "monitor", "usb", "scenes", "assign")
PAGE_NAMES = {
    "0": ("Home", "Config", "Gate", "Dyn", "EQ", "Mix", "Main"), "1": ("Channel", "MixBus", "Aux/FX", "In/Out", "RTA"),
    "2": ("Home", "ANAOUT", "AUXOUT", "P16OUT", "CARDOUT", "AESAOUT", "AESBOUT", "XLROUT"),
    "3": ("Global", "Conf", "Remote", "Network", "Names", "Preamps", "Card"), "4": ("Chan", "Effect", "Route"),
    "5": ("Home", *(f"FX{i}" for i in range(1, 9))), "6": ("Monitor", "Talk A", "Talk B", "OSC"),
    "7": ("Home", "Config"), "8": ("Home", "Scenes", "Bit", "ParSafe", "ChnSafe", "Midi"),
    "9": ("Home", "Set A", "Set B", "Set C"),
}  # fmt: skip
REMOTE_BUTTONS = ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "Undo", "Save", "<Bank", ">Bank", "<CHN", ">CHN", "UP",
                  "DOWN", "LEFT", "RIGHT", "STOP", "PLAY", "REC", "FF", "REW", "MRK/RTZ", "CYCLE", "SCRUB", "NDG/SHUT",
                  "DROP/IN", "REP/OUT", "CLI/OFF", "READ", "WRITE", "TOUCH", "TRIM", "LATCH")
DYN_PARAMS = {"@": "fader", "A": "gate threshold", "B": "gate range", "C": "gate attack", "D": "gate hold",
              "E": "gate release", "F": "dynamics threshold", "G": "dynamics ratio", "H": "dynamics knee",
              "I": "dynamics make-up gain", "J": "dynamics attack", "K": "dynamics hold", "L": "dynamics release"}
USB_RECORDER = ("stop", "play", "record", "pause", "play/stop", "play/pause", "rec/stop", "rec/pause",
                "previous track", "next track")
SD_RECORDER = ("stop", "play", "record", "pause", "play/stop", "play/pause", "add marker", "previous marker",
               "next marker", "play marker", "select marker", "select session", "USB playback", "channel routing")


def flat_label(n: int) -> str:
    for kind, base, count in (("ch", 0, 32), ("aux", 32, 8), ("fx return", 40, 8), ("bus", 48, 16), ("mtx", 64, 6)):
        if base <= n < base + count:
            return f"{kind} {n - base + 1}"
    return {70: "main LR", 71: "mono"}.get(n) or (f"dca {n - 71}" if 72 <= n <= 79 else f"#{n}")


def describe_code(code: str, button: bool) -> str:
    """Readable meaning of a user-assign code such as 'O62' (mute bus 15) or 'X001' (effect 1 parameter 2)."""
    if code in ("", "-"):
        return "not assigned"
    kind, rest = code[0], code[1:]
    try:
        if kind == "F" and not button:
            return f"fader of {flat_label(int(rest))}"
        if kind == "P" and not button:
            return f"pan of {flat_label(int(rest))}"
        if kind == "S" and not button:
            return f"send of {flat_label(int(rest[:2]))} to bus {int(rest[2:]) + 1}"
        if kind == "X":
            slot, par = int(rest[0]) + 1, int(rest[1:]) + 1
            return f"effect {slot} parameter {par}" + (" (button)" if button else "")
        if kind == "M":
            names = {"C": "control change", "N": "note", "P": "program change", "c": "toggle control change",
                     "n": "toggle note"}
            return f"MIDI {names[rest[0]]} channel {int(rest[1:3])} value {int(rest[3:])}"
        if kind == "R":
            index = int(rest)
            return "remote " + (REMOTE_BUTTONS[index] if button and index < len(REMOTE_BUTTONS) else
                                "jog" if index == 8 and not button else f"{index + 1}")
        if kind == "D" and not button:
            return f"selected channel {DYN_PARAMS.get(rest, rest)}"
        if kind == "U" and not button:
            return ("X-Live locator", "X-Live marker list", "X-Live session list")[int(rest)]
        if kind == "U":
            return f"SD recorder: {SD_RECORDER[int(rest)]}"
        if kind == "T":
            return f"USB recorder: {USB_RECORDER[int(rest)]}"
        if kind == "P":
            xx, target, page = int(rest[:2]), int(rest[2]), rest[3]
            name = PAGE_NAMES[str(target)][int(page)] if page.isdigit() else "sends on faders"
            return f"jump to {flat_label(xx)} page {name}" if target == 0 else f"jump to {PAGE_TARGETS[target]} page {name}"
        if kind == "O":
            n = int(rest)
            return f"mute {flat_label(n)}" if n < 80 else f"mute group {n - 79}"
        if kind == "I":
            return f"insert of {flat_label(int(rest))}"
        if kind == "S":
            what = {"9": "show control", "4": "cue", "0": "scene", "2": "snippet"}[rest[0]]
            number = int(rest[1:])
            return f"{what} {('previous', 'next', 'undo', 'go')[number] if rest[0] == '9' else number}"
        if kind == "L":
            n = int(rest)
            return f"X-Live session {n}" if n < 100 else f"X-Live marker {n - 100}"
        if kind == "A":
            return f"automix group {'XY'[int(rest)]} enable"
    except (ValueError, IndexError, KeyError):
        pass
    return f"unknown code {code!r}"


def register(mcp: Any, console: Console) -> None:
    def send_all(label: str, commands: list[tuple[str, tuple[Any, ...]]]) -> dict[str, Any]:
        """Typed commands for things that are status rather than mix (journalled, not undoable)."""
        for address, _ in commands:
            console.guard(address)
        change_id = console.record(label, {}, {}, undoable=False)
        with console.link.lock:
            for address, args in commands:
                console.link.send(address, *args)
        return {"change_id": change_id, "label": label}

    def peek(path: str) -> Any:
        """A value of the status tree (text as text), or None when this desk does not have it."""
        try:
            tokens = parse_line(console.read(path))[1]
        except X32Error:
            return None
        if len(tokens) == 1:
            return value_of("", tokens[0])
        return unquote(" ".join(tokens)).strip() if tokens else None

    # ---- solo and monitoring ---------------------------------------------------------------------------------

    @mcp.tool()
    def x32_solo(
        strips: Annotated[list[str] | None, Field(description="Strips to solo or release, e.g. ['ch 1']")] = None,
        solo: Annotated[bool, Field(description="true solos the strips, false releases them")] = True,
        clear_all: Annotated[bool, Field(description="Release every solo (the CLEAR SOLO button)")] = False,
    ) -> dict[str, Any]:
        """Solo strips to the monitor/headphones (not the PA unless the monitor feeds it). Returns whether any solo is
        active afterwards."""
        commands: list[tuple[str, tuple[Any, ...]]] = []
        if clear_all:
            commands.append(("/-action/clearsolo", (1,)))
        for text in strips or []:
            s = parse_strip(text)
            commands.append((f"/-stat/solosw/{s.flat + 1:02d}", (int(solo),)))
        if not commands:
            raise X32Error("Give strips or clear_all.")
        result = send_all("Solo " + ("clear" if clear_all else ", ".join(strips or [])), commands)
        time.sleep(0.2)
        return {**result, "any_solo_active": bool(peek("/-stat/solo"))}

    @mcp.tool()
    def x32_monitor(
        level_db: Annotated[float | None, Field(description="Monitor/headphone level, -90 to +10 dB")] = None,
        source: Annotated[Literal["OFF", "LR", "LR+C", "LRPFL", "LRAFL", "AUX56", "AUX78"] | None, Field(
            description="What the monitor plays when nothing is soloed")] = None,
        source_trim_db: Annotated[float | None, Field(ge=-18, le=18, description="Steps of 0.5")] = None,
        dim: bool | None = None,
        dim_attenuation_db: Annotated[float | None, Field(ge=-40, le=0)] = None,
        mono: bool | None = None,
        mute: bool | None = None,
        delay_on: bool | None = None,
        delay_ms: Annotated[float | None, Field(ge=0.3, le=500)] = None,
        channel_solo_mode: Literal["PFL", "AFL"] | None = None,
        bus_solo_mode: Literal["PFL", "AFL"] | None = None,
        dca_solo_mode: Literal["PFL", "AFL"] | None = None,
        exclusive_solo: bool | None = None,
        follow_select: Annotated[bool | None, Field(description="Solo follows the selected channel")] = None,
    ) -> dict[str, Any]:
        """Monitor section (control room / headphones): level, source, dim, mono, delay and solo modes. Without
        arguments returns the current settings."""
        def onoff(v: bool) -> str:
            return "ON" if v else "OFF"

        settings = {
            "level": None if level_db is None else db_token(level_db), "source": source,
            "sourcetrim": None if source_trim_db is None else f"{round(source_trim_db * 2) / 2:.1f}",
            "dim": None if dim is None else onoff(dim), "dimatt": None if dim_attenuation_db is None
            else f"{dim_attenuation_db:.0f}", "mono": None if mono is None else onoff(mono),
            "mute": None if mute is None else onoff(mute), "delay": None if delay_on is None else onoff(delay_on),
            "delaytime": None if delay_ms is None else f"{delay_ms:.1f}", "chmode": channel_solo_mode,
            "busmode": bus_solo_mode, "dcamode": dca_solo_mode,
            "exclusive": None if exclusive_solo is None else onoff(exclusive_solo),
            "followsel": None if follow_select is None else onoff(follow_select),
        }
        lines = [f"/config/solo/{leaf} {token}" for leaf, token in settings.items() if token is not None]
        if not lines:
            return dict(zip(MONITOR_FIELDS, console.tokens("/config/solo"), strict=False))
        return console.write(lines, "Monitor")

    @mcp.tool()
    def x32_talkback(
        channel: Annotated[Literal["A", "B"], Field(description="Talkback channel A or B")],
        active: Annotated[bool | None, Field(description="Open (true) or close (false) the talkback mic NOW. It is "
                                             "heard in the destinations")] = None,
        level_db: Annotated[float | None, Field(description="-90 to +10")] = None,
        destinations: Annotated[list[str] | None, Field(description="Where it goes, replacing the list: 'bus 1'..'bus 16', "
                                "'lr', 'mono'")] = None,
        latch: bool | None = None,
        dim: Annotated[bool | None, Field(description="Dim the monitor while talking")] = None,
        source: Annotated[Literal["INT", "EXT"] | None, Field(description="Internal or external talkback mic input "
                          "(shared by A and B)")] = None,
    ) -> dict[str, Any]:
        """Talkback A/B: level, destinations and opening the mic. Opening it is audible in every destination."""
        lines = []
        base = f"/config/talk/{channel}"
        if level_db is not None:
            lines.append(f"{base}/level {db_token(level_db)}")
        if latch is not None:
            lines.append(f"{base}/latch {'ON' if latch else 'OFF'}")
        if dim is not None:
            lines.append(f"{base}/dim {'ON' if dim else 'OFF'}")
        if destinations is not None:
            bits = []
            for d in destinations:
                key = d.strip().lower()
                if key in ("lr", "main"):
                    bits.append(17)
                elif key in ("mono", "mc", "m/c"):
                    bits.append(18)
                else:
                    bits.append(parse_strip(d, "bus").index)
            lines.append(f"{base}/destmap {list_to_bits(bits, 18)}")
        if source is not None:
            lines.append(f"/config/talk/source {source}")
        result = console.write(lines, f"Talkback {channel}") if lines else {}
        if active is not None:
            result["talk"] = send_all(f"Talkback {channel} {'on' if active else 'off'}",
                                      [(f"/-stat/talk/{channel}", (int(active),))])
        if not result:
            tokens = console.tokens(base)
            return {"level_db": value_of("", tokens[0]), "latch": tokens[1], "dim": tokens[2],
                    "destinations": ["lr" if i == 17 else "mono" if i == 18 else f"bus {i}" for i in bits_to_list(tokens[3], 18)]}
        return result

    @mcp.tool()
    def x32_oscillator(
        on: Annotated[bool | None, Field(description="Start or stop the tone. It plays into the chosen destination "
                                         "immediately: set a low level and destination first")] = None,
        level_db: Annotated[float | None, Field(description="-90 to +10; use low levels")] = None,
        type: Literal["SINE", "PINK", "WHITE"] | None = None,
        frequency_hz: Annotated[float | None, Field(ge=20, le=20000, description="Sine frequency")] = None,
        destination: Annotated[str | None, Field(description="'bus 1'-'bus 16', 'L', 'R', 'L+R', 'mono', 'mtx 1'-'mtx 6'")] = None,
    ) -> dict[str, Any]:
        """Test tone generator: type, frequency, level and destination, and on/off. Without arguments returns the
        settings."""
        lines = []
        if level_db is not None:
            lines.append(f"/config/osc/level {db_token(level_db)}")
        if type is not None:
            lines.append(f"/config/osc/type {type}")
        if frequency_hz is not None:
            lines += [f"/config/osc/f1 {frequency_hz:g}", "/config/osc/fsel F1"]
        if destination is not None:
            key = destination.strip().lower().replace("lr", "l+r")
            match = next((i for i, d in enumerate(OSC_DESTS) if d.lower() == key), None)
            if match is None:
                raise X32Error(f"Destination {destination!r} is not one of: {', '.join(OSC_DESTS)}.")
            lines.append(f"/config/osc/dest {match}")
        result = console.write(lines, "Oscillator") if lines else {}
        if on is not None:
            result["switch"] = send_all(f"Oscillator {'on' if on else 'off'}", [("/-stat/osc/on", (int(on),))])
        if not result:
            tokens = console.tokens("/config/osc")
            return {"level_db": value_of("", tokens[0]), "f1_hz": value_of("", tokens[1]), "f2_hz": value_of("", tokens[2]),
                    "frequency_select": tokens[3], "type": tokens[4], "destination": OSC_DESTS[int(tokens[5])],
                    "on": bool(peek("/-stat/osc/on"))}
        return result

    # ---- recorders -------------------------------------------------------------------------------------------

    @mcp.tool()
    def x32_recorder(
        action: Annotated[Literal["status", "stop", "play", "pause", "record", "next", "previous"], Field(
            description="Transport of the USB stick recorder/player")] = "status",
        gain_db: Annotated[float | None, Field(ge=-6, le=24, description="Record gain for both channels, steps of 0.5")] = None,
        autoplay: Annotated[bool | None, Field(description="Play the whole folder instead of a single track")] = None,
    ) -> dict[str, Any]:
        """USB stick recorder/player (not the X-Live! card): transport and gain. Returns the state, current file and
        times."""
        result: dict[str, Any] = {}
        lines = []
        if gain_db is not None:
            lines += [f"/config/tape/gainL {round(gain_db * 2) / 2:.1f}", f"/config/tape/gainR {round(gain_db * 2) / 2:.1f}"]
        if autoplay is not None:
            lines.append(f"/config/tape/autoplay {'ON' if autoplay else 'OFF'}")
        if lines:
            result["config"] = console.write(lines, "USB recorder settings")
        state = {"stop": 0, "pause": 1, "play": 2, "record": 4}
        if action in state:
            result["transport"] = send_all(f"USB recorder {action}", [("/-stat/tape/state", (state[action],))])
        elif action in ("next", "previous"):
            result["transport"] = send_all(f"USB recorder {action} track", [("/-action/playtrack", (1 if action == "next" else -1,))])
        time.sleep(0.3)
        names = ("stopped", "paused", "playing", "paused recording", "recording", "fast forward", "rewind")
        code = peek("/-stat/tape/state")
        result["state"] = names[code] if isinstance(code, int) and 0 <= code < len(names) else code
        result["file"] = peek("/-stat/tape/file")
        result["elapsed_s"], result["remaining_s"] = peek("/-stat/tape/etime"), peek("/-stat/tape/rtime")
        return result

    @mcp.tool()
    def x32_xlive(
        action: Annotated[Literal["status", "stop", "play", "pause", "record", "add_marker", "select_session",
                                  "select_marker", "save_marker", "goto", "clear_alert", "delete_session",
                                  "format_card"], Field(description="delete_session and format_card are switched off "
                                  "by the owner and return an error")] = "status",
        number: Annotated[int | None, Field(ge=1, le=100, description="Session or marker number")] = None,
        position_ms: Annotated[int | None, Field(ge=0, le=86399999, description="For goto")] = None,
    ) -> dict[str, Any]:
        """X-Live! SD card recorder: transport, markers, session selection and status. Needs the X-Live! card."""
        if peek("/-urec/sessionmax") is None and action == "status":
            return {"installed": False, "note": "No X-Live! card answers on this desk."}
        simple = {"stop": 0, "pause": 1, "play": 2, "record": 3}
        with_number = {"select_session": "selsession", "select_marker": "selmarker", "save_marker": "savemarker",
                       "delete_session": "delsession"}
        command: tuple[str, tuple[Any, ...]] | None = None
        if action in simple:
            command = ("/-stat/urec/state", (simple[action],))
        elif action == "add_marker":
            command = ("/-action/addmarker", (1,))
        elif action == "clear_alert":
            command = ("/-action/clearalert", (1,))
        elif action == "format_card":
            command = ("/-action/formatcard", (1,))
        elif action == "goto":
            if position_ms is None:
                raise X32Error("goto needs position_ms.")
            command = ("/-action/setposition", (position_ms,))
        elif action in with_number:
            if number is None:
                raise X32Error(f"{action} needs a number.")
            command = (f"/-action/{with_number[action]}", (number,))
        result: dict[str, Any] = send_all(f"X-Live {action}", [command]) if command else {}
        if command:
            time.sleep(0.3)
        info = {k: peek(f"/-urec/{k}") for k in ("sessionmax", "sessionpos", "markermax", "markerpos", "sessionlen",
                                                  "tracks", "sd1state", "sd1info", "sd2state", "sd2info", "errormessage")}
        code = peek("/-stat/urec/state")
        info["state"] = ("stopped", "paused", "playing", "recording")[code] if isinstance(code, int) and 0 <= code < 4 else code
        info["elapsed_ms"], info["remaining_ms"] = peek("/-stat/urec/etime"), peek("/-stat/urec/rtime")
        count = info["sessionmax"] if isinstance(info["sessionmax"], int) else 0
        info["sessions"] = {str(n): peek(f"/-urec/session/{n:03d}/name") for n in range(1, min(count, 100) + 1)}
        return {**result, **info}

    # ---- screen and user controls ----------------------------------------------------------------------------

    @mcp.tool()
    def x32_screen(
        select: Annotated[str | None, Field(description="Select a strip on the desk, e.g. 'ch 5'")] = None,
        screen: Literal["HOME", "METERS", "ROUTING", "SETUP", "LIBRARY", "EFFECTS", "MONITOR", "USB", "SCENES",
                        "ASSIGN"] | None = None,
        page: Annotated[str | None, Field(description="Page within the screen. HOME: HOME CONFIG GATE DYN EQ SENDS MAIN; "
                        "METERS: CHANNEL MIXBUS AUXFX INOUT RTA AUTOMIX; ROUTING: HOME AES50A AES50B CARDOUT XLROUT "
                        "ANAOUT AUXOUT P16OUT USER; SETUP: GLOBAL CONFIG REMOTE NETWORK NAMES PREAMPS CARD; LIBRARY: "
                        "CHANNEL EFFECTS ROUTING MONITOR; EFFECTS: HOME FX1-FX8; MONITOR: MONITOR TALKA TALKB OSC; USB: "
                        "HOME CONFIG; SCENES: CUES SCENES SNIPPETS PARAMSAFE CHANSAFE MIDI; ASSIGN: HOME SETA SETB SETC")] = None,
        channel_bank: Annotated[Literal[*CHANNEL_BANKS] | None, Field(description="Left fader bank")] = None,
        group_bank: Annotated[Literal[*GROUP_BANKS] | None, Field(description="Right fader bank")] = None,
        sends_on_faders: bool | None = None,
    ) -> dict[str, Any]:
        """Control the desk's own display and fader banks: select a strip, open a screen page, switch fader banks or
        sends-on-faders. Does not change the audio."""
        commands: list[tuple[str, tuple[Any, ...]]] = []
        if select is not None:
            commands.append(("/-stat/selidx", (parse_strip(select).flat,)))
        if screen is not None:
            commands.append(("/-stat/screen/screen", (SCREENS.index(screen),)))
        if page is not None:
            target = screen or "HOME"
            if page.upper() not in PAGES[target]:
                raise X32Error(f"Page {page!r} does not exist on {target}. Valid: {', '.join(PAGES[target])}.")
            commands.append((f"/-stat/screen/{SCREEN_PAGE_NODE[target]}/page", (PAGES[target].index(page.upper()),)))
        if channel_bank is not None:
            commands.append(("/-stat/chfaderbank", (CHANNEL_BANKS.index(channel_bank),)))
        if group_bank is not None:
            commands.append(("/-stat/grpfaderbank", (GROUP_BANKS.index(group_bank),)))
        if sends_on_faders is not None:
            commands.append(("/-stat/sendsonfader", (int(sends_on_faders),)))
        if not commands:
            raise X32Error("Nothing to do: give select, screen, page, channel_bank, group_bank or sends_on_faders.")
        return send_all("Screen", commands)

    @mcp.tool()
    def x32_assign_controls(
        layer: Annotated[Literal["A", "B", "C"], Field(description="User control set")],
        encoders: Annotated[dict[str, str] | None, Field(description="Encoder 1-4 -> code, e.g. {'1': 'F00'}")] = None,
        buttons: Annotated[dict[str, str] | None, Field(description="Button 5-12 -> code, e.g. {'5': 'O62'}")] = None,
        color: Annotated[str | None, Field(description="Layer colour: OFF RD GN YE BL MG CY WH, or with 'i'")] = None,
    ) -> dict[str, Any]:
        """The user assign section (3 layers A/B/C of 4 encoders and 8 buttons). Without values returns each control
        with a readable meaning. Codes: '-' none; encoders Fnn fader, Pnn pan, Snnbb send nn to bus bb (0-15), Xsnn
        effect slot s (0-7) parameter nn (0-63), Mtccvvv MIDI (t C/N/P, cc channel, vvv value), Rnnn remote, Dx
        selected-channel parameter, Ux X-Live; buttons Onn mute, Inn insert, Pnnyz page jump, Xsnn effect button,
        S9nn show control (00 prev 01 next 02 undo 03 go), S0nn scene, S4nn cue, S2nn snippet, Tx USB recorder, Uxx SD
        recorder, Lnnn session/marker, Ax automix, Rnnn remote key. nn for strips: 00-31 ch, 32-39 aux, 40-47 fx
        return, 48-63 bus, 64-69 matrix, 70 LR, 71 mono, 72-79 DCA (buttons: 80-85 mute groups)."""
        base = f"/config/userctrl/{layer}"
        lines = []
        for leaf, given, width in (("enc", encoders, 4), ("btn", buttons, 8)):
            if given:
                current = [unquote(t) for t in console.tokens(f"{base}/{leaf}")]
                first = 1 if leaf == "enc" else 5
                for key, code in given.items():
                    if not key.isdigit() or not first <= int(key) < first + width:
                        raise X32Error(f"{'Encoders' if leaf == 'enc' else 'Buttons'} are numbered {first}-{first + width - 1}.")
                    current[int(key) - first] = code
                lines.append(f"{base}/{leaf} " + " ".join(quote(c, 7) for c in current))
        if color is not None:
            match = next((c for c in COLORS if c.lower() == color.lower()), None)
            if match is None:
                raise X32Error(f"Colour {color!r} is not one of {', '.join(COLORS)}.")
            lines.append(f"{base} {match}")
        if lines:
            return console.write(lines, f"User controls {layer}")
        out: dict[str, Any] = {"color": console.tokens(base)[0]}
        for leaf, first in (("enc", 1), ("btn", 5)):
            out["encoders" if leaf == "enc" else "buttons"] = {
                str(i): f"{unquote(t)} = {describe_code(unquote(t), leaf == 'btn')}"
                for i, t in enumerate(console.tokens(f"{base}/{leaf}"), first)}
        return out

    @mcp.tool()
    def x32_preferences(
        settings: Annotated[dict[str, str | int | float | bool] | None, Field(description="Name -> value. " + PREFS_HELP)]
        = None,
    ) -> dict[str, Any]:
        """Console preferences (display brightness, confirmations, show control mode, mute behaviour, device name).
        Without settings returns the current values. Network and clock settings are not included."""
        current = dict(zip(PREFS_ORDER, console.tokens("/-prefs"), strict=False))
        if not settings:
            out: dict[str, Any] = {}
            for key, (leaf, kind) in PREFS.items():
                if leaf in current:
                    token = current[leaf]
                    out[key] = unquote(token) if kind == "text" else token == "ON" if kind == "bool" else value_of(leaf, token)
            return out
        lines = []
        for key, value in settings.items():
            if key not in PREFS:
                raise X32Error(f"Unknown preference {key!r}. Valid: {', '.join(PREFS)}.")
            leaf, kind = PREFS[key]
            if kind == "bool":
                token = "ON" if (value if isinstance(value, bool) else str(value).upper() in ("ON", "TRUE", "1")) else "OFF"
            elif kind == "text":
                token = quote(str(value))
            elif isinstance(kind[0], str):
                match = next((o for o in kind if o.lower() == str(value).lower()), None)
                if match is None:
                    raise X32Error(f"{key} takes one of {', '.join(kind)}.")
                token = match
            else:
                number = float(value)
                if not kind[0] <= number <= kind[1]:
                    raise X32Error(f"{key} goes from {kind[0]} to {kind[1]}.")
                token = f"{number:g}"
            lines.append(f"/-prefs/{leaf} {token}")
        return console.write(lines, "Preferences")
