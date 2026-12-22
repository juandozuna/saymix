"""Signal routing: preamps, channel sources, input and output blocks, output patch and user routing."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import Field

from ..console import Console
from ..osc import X32Error
from ..values import parse_line
from .overview import OUTPUT_SOURCES, SOURCE_NAMES, parse_source, strips_of

_AES_OUT = (
    "AN1-8", "AN9-16", "AN17-24", "AN25-32", "A1-8", "A9-16", "A17-24", "A25-32", "A33-40", "A41-48", "B1-8", "B9-16",
    "B17-24", "B25-32", "B33-40", "B41-48", "CARD1-8", "CARD9-16", "CARD17-24", "CARD25-32", "OUT1-8", "OUT9-16",
    "P161-8", "P169-16", "AUX1-6/Mon", "AuxIN1-6/TB", "UOUT1-8", "UOUT9-16", "UOUT17-24", "UOUT25-32", "UOUT33-40",
    "UOUT41-48", "UIN1-8", "UIN9-16", "UIN17-24", "UIN25-32",
)  # fmt: skip
_XLR_ODD = (
    "AN1-4", "AN9-12", "AN17-20", "AN25-28", "A1-4", "A9-12", "A17-20", "A25-28", "A33-36", "A41-44", "B1-4", "B9-12",
    "B17-20", "B25-28", "B33-36", "B41-44", "CARD1-4", "CARD9-12", "CARD17-20", "CARD25-28", "OUT1-4", "OUT9-12",
    "P161-4", "P169-12", "AUX/CR", "AUX/TB", "UOUT1-4", "UOUT9-12", "UOUT17-20", "UOUT25-28", "UOUT33-36", "UOUT41-44",
    "UIN1-4", "UIN9-12", "UIN17-20", "UIN25-28",
)  # fmt: skip
_XLR_EVEN = (
    "AN5-8", "AN13-16", "AN21-24", "AN29-32", "A5-8", "A13-16", "A21-24", "A29-32", "A37-40", "A45-48", "B5-8", "B13-16",
    "B21-24", "B29-32", "B37-40", "B45-48", "CARD5-8", "CARD13-16", "CARD21-24", "CARD29-32", "OUT5-8", "OUT13-16",
    "P165-8", "P1613-16", "AUX/CR", "AUX/TB", "UOUT5-8", "UOUT13-16", "UOUT21-24", "UOUT29-32", "UOUT37-40",
    "UOUT45-48", "UIN5-8", "UIN13-16", "UIN21-24", "UIN29-32",
)  # fmt: skip
INPUT_SOURCES = (
    "AN1-8", "AN9-16", "AN17-24", "AN25-32", "A1-8", "A9-16", "A17-24", "A25-32", "A33-40", "A41-48", "B1-8", "B9-16",
    "B17-24", "B25-32", "B33-40", "B41-48", "CARD1-8", "CARD9-16", "CARD17-24", "CARD25-32", "UIN1-8", "UIN9-16",
    "UIN17-24", "UIN25-32",
)  # fmt: skip
AUX_SOURCES = (
    "AUX1-4", "AN1-2", "AN1-4", "AN1-6", "A1-2", "A1-4", "A1-6", "B1-2", "B1-4", "B1-6", "CARD1-2", "CARD1-4",
    "CARD1-6", "UIN1-2", "UIN1-4", "UIN1-6",
)  # fmt: skip
INPUT_BLOCKS = ("1-8", "9-16", "17-24", "25-32", "AUX")
OUTPUT_BLOCKS = {
    "AES50A": ("1-8", "9-16", "17-24", "25-32", "33-40", "41-48"),
    "AES50B": ("1-8", "9-16", "17-24", "25-32", "33-40", "41-48"),
    "CARD": ("1-8", "9-16", "17-24", "25-32"),
    "OUT": ("1-4", "5-8", "9-12", "13-16"),
}
OUTPUT_TAPS = ("IN/LC", "IN/LC+M", "<-EQ", "<-EQ+M", "EQ->", "EQ->+M", "PRE", "PRE+M", "POST")
OUTPUT_COUNT = {"main": 16, "aux": 6, "p16": 16, "aes": 2, "rec": 2}


def _user_names(count: int) -> list[str]:
    names = ["OFF", *(f"Local In {i}" for i in range(1, 33)), *(f"AES50-A {i}" for i in range(1, 49)),
             *(f"AES50-B {i}" for i in range(1, 49)), *(f"Card In {i}" for i in range(1, 33)),
             *(f"Aux In {i}" for i in range(1, 7)), "TB Internal", "TB External"]
    names += [*(f"Output {i}" for i in range(1, 17)), *(f"P16 {i}" for i in range(1, 17)),
              *(f"AUX {i}" for i in range(1, 7)), "Monitor L", "Monitor R"]
    return names[:count]


USER_IN, USER_OUT = _user_names(169), _user_names(209)


def _norm(text: str | int) -> str:
    return re.sub(r"[^a-z0-9/+<>-]", "", str(text).lower())


def pick(value: str | int, valid: tuple[str, ...] | list[str], what: str) -> str:
    """A value from a list of valid names, ignoring case and spaces; the error lists the valid ones."""
    found = {_norm(v): v for v in valid}.get(_norm(value))
    if found is None:
        raise X32Error(f"{value!r} is not a valid {what}. Valid: {', '.join(valid)}.")
    return found


def pick_index(value: str | int, names: list[str], what: str) -> int:
    if isinstance(value, int) or str(value).strip().isdigit():
        if 0 <= int(value) < len(names):
            return int(value)
        raise X32Error(f"{what} number {value} is out of range 0-{len(names) - 1}.")
    index = {_norm(n): i for i, n in enumerate(names)}.get(_norm(value))
    if index is None:
        raise X32Error(f"{value!r} is not a valid {what}. Valid: {', '.join(names)}.")
    return index


def output_source(value: str | int) -> int:
    """Index of an output source; also accepts 'bus 3', 'mtx 2', 'ch 5', 'aux 1', 'mono', 'main l', 'main r'."""
    text = _norm(value)
    for pattern, template in ((r"(?:mix)?bus(\d+)", "MixBus {:02d}"), (r"(?:matrix|mtx)(\d)", "Matrix {}"),
                              (r"(?:ch|channel)(\d+)", "DirectOut Ch {:02d}"), (r"aux(\d)", "DirectOut Aux {}")):
        if m := re.fullmatch(pattern, text):
            return OUTPUT_SOURCES.index(template.format(int(m[1])))
    alias = {"mono": "M/C", "mc": "M/C", "mainl": "Main L", "mainr": "Main R", "l": "Main L", "r": "Main R"}
    return pick_index(alias.get(text, value), OUTPUT_SOURCES, "output source")


def register(mcp: Any, console: Console) -> None:
    def headamp_of(channel_flat: int) -> int:
        reply = console.link.query(f"/-ha/{channel_flat:02d}/index")
        return int(reply[0])

    @mcp.tool()
    def x32_preamp(
        strips: Annotated[list[str] | None, Field(description="Channels or aux inputs, e.g. ['ch 1']")] = None,
        headamps: Annotated[list[int] | None, Field(description="Or headamp indexes: 0-31 local XLR, 32-79 AES50-A "
                                                    "stage boxes, 80-127 AES50-B")] = None,
        gain_db: Annotated[float | None, Field(description="-12 to +60, steps of 0.5")] = None,
        phantom: Annotated[bool | None, Field(description="+48 V. Mute the channel first: it thumps, and it can "
                                              "damage ribbon and some other mics")] = None,
    ) -> dict[str, Any]:
        """Microphone preamp gain and +48 V of channels. The headamp of a channel is looked up first. If it is -1 the
        channel is fed by a digital source (card, USB, AES50 mix, ...) that has no preamp: gain and phantom do not
        apply; change the source with x32_channel_source or x32_input_routing, or use trim in x32_filters. With
        neither gain nor phantom given, returns the current values."""
        if not strips and not headamps:
            raise X32Error("Give strips or headamps.")
        targets: dict[str, int] = {}
        missing = []
        for s in strips_of(strips, "ch", "auxin") if strips else []:
            index = headamp_of(s.flat)
            if index < 0:
                missing.append(str(s))
            else:
                targets[str(s)] = index
        if missing:
            raise X32Error(f"{', '.join(missing)} {'has' if len(missing) == 1 else 'have'} no preamp: the strip is fed "
                           "by a digital source (headamp index -1). Preamp gain and 48V do not apply; see "
                           "x32_channel_source and x32_input_routing.")
        for h in headamps or []:
            if not 0 <= h <= 127:
                raise X32Error(f"Headamp {h} does not exist (0-127).")
            targets[f"headamp {h}"] = h
        if gain_db is None and phantom is None:
            return {name: dict(zip(("gain_db", "phantom"), console.tokens(f"/headamp/{h:03d}"), strict=True))
                    for name, h in targets.items()}
        lines = []
        for h in targets.values():
            if gain_db is not None:
                if not -12 <= gain_db <= 60:
                    raise X32Error("Preamp gain goes from -12 to +60 dB.")
                lines.append(f"/headamp/{h:03d}/gain {round(gain_db * 2) / 2:+.1f}")
            if phantom is not None:
                lines.append(f"/headamp/{h:03d}/phantom {'ON' if phantom else 'OFF'}")
        return {**console.write(lines, f"Preamp {', '.join(targets)}"), "headamps": targets}

    @mcp.tool()
    def x32_channel_source(
        strips: Annotated[list[str], Field(description="Channels or aux inputs")],
        source: Annotated[str | int, Field(description="OFF, In01-In32, Aux1-Aux6, USB L, USB R, Fx1L-Fx4R, Bus01-Bus16 "
                                           "(or the number 0-64)")],
    ) -> dict[str, Any]:
        """Choose which console input feeds a channel or aux strip (the input after the input blocks, see
        x32_input_routing). 'In05' is input 5 of the input stage."""
        found = strips_of(strips, "ch", "auxin")
        index = parse_source(source)
        return console.write([f"{s.path}/config/source {index}" for s in found],
                             f"Source {', '.join(map(str, found))} = {SOURCE_NAMES[index]}")

    @mcp.tool()
    def x32_input_routing(
        blocks: Annotated[dict[str, str] | None, Field(description="Block -> source, e.g. {'1-8': 'CARD1-8', "
                           "'AUX': 'A1-6'}. Blocks 1-8, 9-16, 17-24, 25-32 and AUX")] = None,
        bank: Annotated[Literal["IN", "PLAY"], Field(description="IN is the live input stage, PLAY the playback "
                        "bank used when the switch is on PLAY")] = "IN",
        switch: Annotated[Literal["REC", "PLAY"] | None, Field(description="Switch the input stage between the IN "
                          "bank and the PLAY bank (all channels change at once)")] = None,
    ) -> dict[str, Any]:
        """Input blocks: which physical input group (local XLR 'AN', AES50 A/B, card, USB 'UIN') feeds each group of
        8 console inputs. Without arguments returns both banks. Valid sources for blocks 1-8..25-32:
        AN1-8 AN9-16 AN17-24 AN25-32 A1-8..A41-48 B1-8..B41-48 CARD1-8..CARD25-32 UIN1-8..UIN25-32; for AUX: AUX1-4
        AN1-2/4/6 A1-2/4/6 B1-2/4/6 CARD1-2/4/6 UIN1-2/4/6. Re-patching changes what every channel hears."""
        lines = []
        for block, source in (blocks or {}).items():
            key = pick(block, INPUT_BLOCKS, "input block")
            valid = AUX_SOURCES if key == "AUX" else INPUT_SOURCES
            lines.append(f"/config/routing/{bank}/{key} {pick(source, valid, f'source for block {key}')}")
        if switch is not None:
            lines.append(f"/config/routing/routswitch {switch}")
        if not lines:
            return {"switch": console.tokens("/config/routing")[0],
                    **{n: dict(zip(INPUT_BLOCKS, console.tokens(f"/config/routing/{n}"), strict=False))
                       for n in ("IN", "PLAY")}}
        return console.write(lines, f"Input routing {bank}")

    @mcp.tool()
    def x32_output_blocks(
        block: Annotated[Literal["AES50A", "AES50B", "CARD", "OUT"], Field(description="OUT = the 16 XLR outputs")],
        settings: Annotated[dict[str, str] | None, Field(description="Sub-block -> source, e.g. {'1-8': 'OUT1-8'}. "
                            "Sub-blocks: AES50A/B 1-8..41-48, CARD 1-8..25-32, OUT 1-4, 5-8, 9-12, 13-16")] = None,
    ) -> dict[str, Any]:
        """Output blocks: which signal group is sent to the AES50 ports, the expansion card or the XLR outputs (e.g.
        OUT1-8 = the console's own outputs 1-8, A1-8 = AES50-A inputs, P161-8 = ultranet, UOUT = user patch). Without
        settings returns the current blocks. The valid names are listed in the error for a wrong value."""
        subs = OUTPUT_BLOCKS[block]
        if not settings:
            return dict(zip(subs, console.tokens(f"/config/routing/{block}"), strict=False))
        lines = []
        for sub, source in settings.items():
            key = pick(sub, subs, f"{block} sub-block")
            valid = (_XLR_EVEN if block == "OUT" and key in ("5-8", "13-16") else _XLR_ODD) if block == "OUT" else _AES_OUT
            lines.append(f"/config/routing/{block}/{key} {pick(source, valid, f'source for {block} {key}')}")
        return console.write(lines, f"Output block {block}")

    @mcp.tool()
    def x32_output_patch(
        group: Annotated[Literal["main", "aux", "p16", "aes", "rec"], Field(
            description="main = 16 XLR outs, aux = 6 aux outs, p16 = 16 ultranet, aes = 2 digital, rec = 2 recorder")],
        outputs: Annotated[list[int], Field(description="Output numbers within the group")],
        source: Annotated[str | int | None, Field(description="e.g. 'Main L', 'M/C', 'bus 3', 'mtx 1', 'ch 5' (direct "
                          "out), 'aux 2', 'Monitor L', 'Talkback', 'OFF' (or the number 0-76)")] = None,
        tap: Annotated[Literal[*OUTPUT_TAPS] | None, Field(description="Signal tap for direct outs; +M adds mono")] = None,
        invert: Annotated[bool | None, Field(description="Polarity invert (not on rec)")] = None,
        delay_ms: Annotated[float | None, Field(description="Output delay 0.3-500 ms (main outputs)")] = None,
        delay_on: bool | None = None,
    ) -> dict[str, Any]:
        """Output patch: what each output sends. Without source/tap/invert/delay, returns the current patch of the
        given outputs. Changing a live output changes what the PA or monitors receive."""
        count = OUTPUT_COUNT[group]
        if not outputs or not all(1 <= n <= count for n in outputs):
            raise X32Error(f"{group} outputs go from 1 to {count}.")
        if (delay_ms is not None or delay_on is not None) and group != "main":
            raise X32Error("Only the main outputs have a delay.")
        if invert is not None and group == "rec":
            raise X32Error("The recorder outputs have no polarity switch.")
        if all(v is None for v in (source, tap, invert, delay_ms, delay_on)):
            lines = console.read_many(f"/outputs/{group}/{n:02d}" for n in outputs)
            rows = {}
            for n in outputs:
                t = parse_line(lines[f"/outputs/{group}/{n:02d}"])[1]
                rows[f"{group} {n}"] = {"source": OUTPUT_SOURCES[int(t[0])], "tap": t[1], **({"invert": t[2]} if len(t) > 2 else {})}
            return rows
        out = []
        for n in outputs:
            base = f"/outputs/{group}/{n:02d}"
            if source is not None:
                out.append(f"{base}/src {output_source(source)}")
            if tap is not None:
                out.append(f"{base}/pos {tap}")
            if invert is not None:
                out.append(f"{base}/invert {'ON' if invert else 'OFF'}")
            if delay_ms is not None:
                if not 0.3 <= delay_ms <= 500:
                    raise X32Error("Output delay goes from 0.3 to 500 ms.")
                out.append(f"{base}/delay/time {delay_ms:.1f}")
            if delay_on is not None:
                out.append(f"{base}/delay/on {'ON' if delay_on else 'OFF'}")
        return console.write(out, f"Output patch {group} {outputs}")

    @mcp.tool()
    def x32_user_routing(
        direction: Annotated[Literal["out", "in"], Field(description="out: the 48 user output slots (UOUT), in: the "
                             "32 user input slots (UIN)")],
        assign: Annotated[dict[str, str | int] | None, Field(description="Slot -> source, e.g. {'1': 'Local In 5', "
                          "'2': 'Card In 7', '3': 'OFF'}")] = None,
    ) -> dict[str, Any]:
        """The user patch: free routing of any input to the 48 UOUT slots (selected in output blocks) or the 32 UIN
        slots (input blocks). Sources: OFF, 'Local In 1-32', 'AES50-A 1-48', 'AES50-B 1-48', 'Card In 1-32',
        'Aux In 1-6', 'TB Internal', 'TB External', and for out also 'Output 1-16', 'P16 1-16', 'AUX 1-6',
        'Monitor L/R' (or the source number). Without assign, returns the slots that are in use."""
        names, count = (USER_OUT, 48) if direction == "out" else (USER_IN, 32)
        node = f"/config/userrout/{direction}"
        if not assign:
            values = console.tokens(node)
            return {f"{direction} {i}": names[int(v)] for i, v in enumerate(values, 1) if int(v) and int(v) < len(names)}
        lines = []
        for slot, source in assign.items():
            if not slot.isdigit() or not 1 <= int(slot) <= count:
                raise X32Error(f"User {direction} slots go from 1 to {count}, not {slot!r}.")
            lines.append(f"{node}/{int(slot):02d} {pick_index(source, names, f'user {direction} source')}")
        return console.write(lines, f"User routing {direction}")

