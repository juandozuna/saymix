"""Channel processing: EQ, gate, dynamics, filters, inserts, automix, effects and copying settings between strips."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from .. import effects
from ..console import Console
from ..nodes import STRIP_NODES
from ..osc import X32Error
from ..strips import Strip, parse_strip
from ..values import parse_line
from .overview import all_strips, key_index, strip_names, strips_of

EXTRA_EQ_TYPES = {"BU6", "BU12", "BS12", "LR12", "BU18", "BU24", "BS24", "LR24"}
EqType = Literal["LCut", "LShv", "PEQ", "VEQ", "HShv", "HCut", "BU6", "BU12", "BS12", "LR12", "BU18", "BU24", "BS24",
                 "LR24"]
KeyFilter = Literal["LC6", "LC12", "HC6", "HC12", "1.0", "2.0", "3.0", "5.0", "10.0"]
RATIOS = ("1.1", "1.3", "1.5", "2.0", "2.5", "3.0", "4.0", "5.0", "7.0", "10", "20", "100")
INSERT_EFFECTS = ("OFF", *(f"FX{i}{s}" for i in range(1, 9) for s in "LR"), *(f"AUX{i}" for i in range(1, 7)))
FX_SOURCES = ("INS", *(f"MIX{i}" for i in range(1, 17)), "M/C")
SECTIONS = {
    "eq": ["eq", *(f"eq/{b}" for b in range(1, 7))],
    "gate": ["gate", "gate/filter"],
    "dynamics": ["dyn", "dyn/filter"],
    "preamp": ["preamp"],
    "delay": ["delay"],
    "sends": [f"mix/{n:02d}" for n in range(1, 17)],
    "mix": ["mix"],
    "groups": ["grp"],
}


def num(label: str, value: float, low: float, high: float, fmt: str = "{:g}") -> str:
    if not low <= value <= high:
        raise X32Error(f"{label} goes from {low:g} to {high:g}, not {value:g}.")
    return fmt.format(value)


def _on(value: bool) -> str:
    return "ON" if value else "OFF"


class EqBand(BaseModel):
    band: Annotated[int, Field(ge=1, le=6, description="1-4 on channels, aux and fx returns; 1-6 on buses, "
                               "matrices and main")]
    type: Annotated[EqType | None, Field(description="LCut LShv PEQ VEQ HShv HCut (matrices and main also BU6 BU12 "
                                         "BS12 LR12 BU18 BU24 BS24 LR24)")] = None
    freq_hz: Annotated[float | None, Field(description="20 to 20000")] = None
    gain_db: Annotated[float | None, Field(description="-15 to +15, steps of 0.25")] = None
    q: Annotated[float | None, Field(description="0.3 (wide) to 10 (narrow)")] = None


def register(mcp: Any, console: Console) -> None:
    def write_each(found: list[Strip], settings: list[tuple[str, str]], label: str) -> dict[str, Any]:
        if not settings:
            raise X32Error("Nothing to set: give at least one value.")
        lines = [f"{s.path}/{leaf} {token}" for s in found for leaf, token in settings]
        return console.write(lines, f"{label} {', '.join(map(str, found))}")

    def key_settings(prefix: str, key_source: str | None, filter_on: bool | None, filter_type: str | None,
                     filter_hz: float | None) -> list[tuple[str, str]]:
        out = []
        if key_source is not None:
            out.append((f"{prefix}/keysrc", str(key_index(key_source))))
        if filter_on is not None:
            out.append((f"{prefix}/filter/on", _on(filter_on)))
        if filter_type is not None:
            out.append((f"{prefix}/filter/type", filter_type))
        if filter_hz is not None:
            out.append((f"{prefix}/filter/f", num("Key filter frequency", filter_hz, 20, 20000)))
        return out

    @mcp.tool()
    def x32_eq(
        strips: list[str],
        on: Annotated[bool | None, Field(description="Switch the whole EQ on or off")] = None,
        bands: Annotated[list[EqBand] | None, Field(description="Only the values given in a band are changed")] = None,
    ) -> dict[str, Any]:
        """Parametric EQ of channels, aux/fx returns, buses, matrices and main (4 bands, 6 on buses/matrices/main).
        Per band: type, freq_hz 20-20000, gain_db +-15, q 0.3-10. The same settings go to every strip given."""
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus", "mtx", "main")
        settings = [("eq/on", _on(on))] if on is not None else []
        for b in bands or []:
            for s in found:
                if b.band > (4 if s.kind in ("ch", "auxin", "fxrtn") else 6):
                    raise X32Error(f"{s} has no EQ band {b.band}.")
                if b.type in EXTRA_EQ_TYPES and s.kind not in ("mtx", "main"):
                    raise X32Error(f"{s} only has the types LCut LShv PEQ VEQ HShv HCut.")
            if b.type:
                settings.append((f"eq/{b.band}/type", b.type))
            if b.freq_hz is not None:
                settings.append((f"eq/{b.band}/f", num("Frequency", b.freq_hz, 20, 20000)))
            if b.gain_db is not None:
                settings.append((f"eq/{b.band}/g", num("EQ gain", b.gain_db, -15, 15, "{:.2f}")))
            if b.q is not None:
                settings.append((f"eq/{b.band}/q", num("Q", b.q, 0.3, 10)))
        return write_each(found, settings, "EQ")

    @mcp.tool()
    def x32_gate(
        strips: list[str],
        on: bool | None = None,
        mode: Literal["EXP2", "EXP3", "EXP4", "GATE", "DUCK"] | None = None,
        threshold_db: Annotated[float | None, Field(description="-80 to 0")] = None,
        range_db: Annotated[float | None, Field(description="3 to 60")] = None,
        attack_ms: Annotated[float | None, Field(description="0 to 120")] = None,
        hold_ms: Annotated[float | None, Field(description="0.02 to 2000")] = None,
        release_ms: Annotated[float | None, Field(description="5 to 4000")] = None,
        key_source: Annotated[str | None, Field(description="'self' or a strip such as 'ch 5'")] = None,
        key_filter_on: bool | None = None,
        key_filter_type: KeyFilter | None = None,
        key_filter_hz: Annotated[float | None, Field(description="20 to 20000")] = None,
    ) -> dict[str, Any]:
        """Noise gate of input channels. Units: dB, ms, Hz. Only the values given are changed."""
        found = strips_of(strips, "ch")
        settings: list[tuple[str, str]] = []
        if on is not None:
            settings.append(("gate/on", _on(on)))
        if mode is not None:
            settings.append(("gate/mode", mode))
        for leaf, label, value, low, high, fmt in (
            ("thr", "Threshold", threshold_db, -80, 0, "{:.1f}"), ("range", "Range", range_db, 3, 60, "{:g}"),
            ("attack", "Attack", attack_ms, 0, 120, "{:g}"), ("hold", "Hold", hold_ms, 0.02, 2000, "{:g}"),
            ("release", "Release", release_ms, 5, 4000, "{:g}"),
        ):
            if value is not None:
                settings.append((f"gate/{leaf}", num(label, value, low, high, fmt)))
        settings += key_settings("gate", key_source, key_filter_on, key_filter_type, key_filter_hz)
        return write_each(found, settings, "Gate")

    @mcp.tool()
    def x32_compressor(
        strips: list[str],
        on: bool | None = None,
        mode: Literal["COMP", "EXP"] | None = None,
        detect: Literal["PEAK", "RMS"] | None = None,
        envelope: Literal["LIN", "LOG"] | None = None,
        threshold_db: Annotated[float | None, Field(description="-60 to 0")] = None,
        ratio: Annotated[float | None, Field(description="One of 1.1 1.3 1.5 2 2.5 3 4 5 7 10 20 100")] = None,
        knee: Annotated[float | None, Field(description="0 to 5")] = None,
        makeup_db: Annotated[float | None, Field(description="0 to 24")] = None,
        attack_ms: Annotated[float | None, Field(description="0 to 120")] = None,
        hold_ms: Annotated[float | None, Field(description="0.02 to 2000")] = None,
        release_ms: Annotated[float | None, Field(description="5 to 4000")] = None,
        position: Annotated[Literal["PRE", "POST"] | None, Field(description="Before or after the EQ")] = None,
        mix_pct: Annotated[float | None, Field(description="Parallel compression, 0 (dry) to 100 (wet)")] = None,
        auto: Annotated[bool | None, Field(description="Auto time constants")] = None,
        key_source: Annotated[str | None, Field(description="'self' or a strip such as 'ch 5'")] = None,
        key_filter_on: bool | None = None,
        key_filter_type: KeyFilter | None = None,
        key_filter_hz: Annotated[float | None, Field(description="20 to 20000")] = None,
    ) -> dict[str, Any]:
        """Compressor/expander of channels, buses, matrices and main. Units: dB, ms, Hz. Only the values given are
        changed. key_source exists on channels and buses only."""
        found = strips_of(strips, "ch", "bus", "mtx", "main")
        if key_source is not None and any(s.kind in ("mtx", "main") for s in found):
            raise X32Error("Matrices and main have no key source; only channels and buses do.")
        settings: list[tuple[str, str]] = []
        if on is not None:
            settings.append(("dyn/on", _on(on)))
        if auto is not None:
            settings.append(("dyn/auto", _on(auto)))
        for leaf, value in (("mode", mode), ("det", detect), ("env", envelope), ("pos", position)):
            if value is not None:
                settings.append((f"dyn/{leaf}", value))
        if ratio is not None:
            match = next((r for r in RATIOS if float(r) == ratio), None)
            if match is None:
                raise X32Error(f"Ratio {ratio:g} is not available. Choose one of {', '.join(RATIOS)}.")
            settings.append(("dyn/ratio", match))
        for leaf, label, value, low, high, fmt in (
            ("thr", "Threshold", threshold_db, -60, 0, "{:.1f}"), ("knee", "Knee", knee, 0, 5, "{:g}"),
            ("mgain", "Make-up gain", makeup_db, 0, 24, "{:.1f}"), ("attack", "Attack", attack_ms, 0, 120, "{:g}"),
            ("hold", "Hold", hold_ms, 0.02, 2000, "{:g}"), ("release", "Release", release_ms, 5, 4000, "{:g}"),
            ("mix", "Mix", mix_pct, 0, 100, "{:g}"),
        ):
            if value is not None:
                settings.append((f"dyn/{leaf}", num(label, value, low, high, fmt)))
        settings += key_settings("dyn", key_source, key_filter_on, key_filter_type, key_filter_hz)
        return write_each(found, settings, "Dynamics")

    @mcp.tool()
    def x32_filters(
        strips: list[str],
        low_cut: Annotated[bool | None, Field(description="High-pass filter on (channels)")] = None,
        low_cut_hz: Annotated[float | None, Field(description="20 to 400 (channels)")] = None,
        low_cut_slope: Annotated[Literal[12, 18, 24] | None, Field(description="dB per octave (channels)")] = None,
        polarity_invert: Annotated[bool | None, Field(description="Channels, aux inputs and matrices")] = None,
        trim_db: Annotated[float | None, Field(description="-18 to +18, channels and aux inputs. Analog inputs: use "
                                               "x32_preamp for the gain; trim is for digital sources")] = None,
        delay_ms: Annotated[float | None, Field(description="Input delay 0.3 to 500 (channels)")] = None,
        delay_on: Annotated[bool | None, Field(description="Switch the input delay")] = None,
    ) -> dict[str, Any]:
        """Low cut (high-pass), polarity, trim and input delay of channels (not all apply to aux inputs/matrices)."""
        found = strips_of(strips, "ch", "auxin", "mtx")
        given = {"low_cut": low_cut, "low_cut_hz": low_cut_hz, "low_cut_slope": low_cut_slope, "delay_ms": delay_ms,
                 "delay_on": delay_on}
        if any(v is not None for v in given.values()) and any(s.kind != "ch" for s in found):
            raise X32Error("Low cut and delay exist on input channels only. Trim and polarity also on aux inputs.")
        if trim_db is not None and any(s.kind == "mtx" for s in found):
            raise X32Error("Matrices have polarity but no trim.")
        settings = []
        for leaf, token in (
            ("preamp/hpon", None if low_cut is None else _on(low_cut)),
            ("preamp/hpf", None if low_cut_hz is None else num("Low cut frequency", low_cut_hz, 20, 400)),
            ("preamp/hpslope", None if low_cut_slope is None else str(low_cut_slope)),
            ("preamp/invert", None if polarity_invert is None else _on(polarity_invert)),
            ("preamp/trim", None if trim_db is None else num("Trim", trim_db, -18, 18, "{:.2f}")),
            ("delay/time", None if delay_ms is None else num("Delay", delay_ms, 0.3, 500, "{:.1f}")),
            ("delay/on", None if delay_on is None else _on(delay_on)),
        ):
            if token is not None:
                settings.append((leaf, token))
        return write_each(found, settings, "Filters")

    @mcp.tool()
    def x32_insert(
        strip: Annotated[str, Field(description="Channel, bus, matrix or main (not aux/fx returns)")],
        effect: Annotated[Literal[*INSERT_EFFECTS] | None, Field(description="Insert send: an effect slot side "
                          "(FX1L..FX8R) or aux output (AUX1..AUX6); OFF clears it")] = None,
        on: bool | None = None,
        position: Literal["PRE", "POST"] | None = None,
    ) -> dict[str, Any]:
        """Insert an effect slot (or aux loop) into a strip. WARNING: an effect input belongs to one strip, so this
        takes the insert away from whichever strip uses it now (it is set to OFF; the result names it). Effect slots
        used as send effects (FX1-4) lose that role for the inserted side. Undoable."""
        s = parse_strip(strip, "ch", "bus", "mtx", "main")
        settings = []
        if effect is not None:
            settings.append(("insert/sel", effect))
        if on is not None:
            settings.append(("insert/on", _on(on)))
        if position is not None:
            settings.append(("insert/pos", position))
        taken_from: list[str] = []
        if effect not in (None, "OFF"):
            others = [o for o in all_strips(("ch", "bus", "mtx", "main")) if o != s]
            lines = console.read_many(f"{o.path}/insert" for o in others)
            taken_from = [str(o) for o in others if parse_line(lines[f"{o.path}/insert"])[1][2] == effect]
        result = write_each([s], settings, "Insert")
        return {**result, "took_insert_from": taken_from}

    @mcp.tool()
    def x32_automix(
        strips: Annotated[list[str], Field(description="Channels 1 to 8 only")],
        group: Annotated[Literal["OFF", "X", "Y"] | None, Field(description="Automix group of the channel")] = None,
        weight_db: Annotated[float | None, Field(description="-12 to +12, steps of 0.5")] = None,
        group_x_enabled: bool | None = None,
        group_y_enabled: bool | None = None,
    ) -> dict[str, Any]:
        """Automix (auto gain sharing for speech mics) on channels 1-8: group membership, weight, and enabling group X
        or Y."""
        found = strips_of(strips, "ch")
        if any(s.index > 8 for s in found):
            raise X32Error("Automix only works on channels 1 to 8.")
        lines = []
        for s in found:
            if group is not None:
                lines.append(f"{s.path}/automix/group {group}")
            if weight_db is not None:
                lines.append(f"{s.path}/automix/weight {num('Weight', weight_db, -12, 12, '{:.1f}')}")
        for leaf, value in (("X", group_x_enabled), ("Y", group_y_enabled)):
            if value is not None:
                lines.append(f"/config/amixenable/{leaf} {_on(value)}")
        if not lines:
            raise X32Error("Nothing to set: give group, weight_db or an enable flag.")
        return console.write(lines, f"Automix {', '.join(map(str, found))}")

    def fx_state(slot: int) -> dict[str, Any]:
        type_name = console.tokens(f"/fx/{slot}")[0]
        out: dict[str, Any] = {"slot": slot, "type": type_name, "name": effects.NAMES.get(type_name, type_name)}
        if slot <= 4:
            left, right = console.tokens(f"/fx/{slot}/source")[:2]
            out["source"] = {"left": left, "right": right}
        if type_name in effects.PARAMS:
            values = console.tokens(f"/fx/{slot}/par")
            out["parameters"] = {f"{p.number}: {p.name}": effects.from_token(p, values[p.number - 1])
                                 for p in effects.PARAMS[type_name] if p.number <= len(values)}
        return out

    @mcp.tool()
    def x32_fx(
        slot: Annotated[int, Field(ge=1, le=8, description="Effect slot. 1-4: send effects (any type); 5-8: insert "
                                   "effects only (EQ, dynamics, ...)")],
        type: Annotated[str | None, Field(description="Effect type code, e.g. HALL PLAT DLY CRS GEQ CMB. Changing "
                                          "the type resets its parameters")] = None,
        source_left: Annotated[str | None, Field(description="Slots 1-4: 'bus 5' (MIX5), 'mono', or 'insert'")] = None,
        source_right: str | None = None,
        params: Annotated[dict[str, float | str] | None, Field(description="Parameters by name or number, e.g. "
                          "{'Pre Delay': 40, 'Decay': 2.1, '5': 12}. Enums by option name. Units as the effect shows "
                          "them (ms, Hz, dB, %)")] = None,
    ) -> dict[str, Any]:
        """Read or set an effect slot: type, input source and parameters by name. With nothing to set, returns the slot
        with its named parameters. Parameter names and ranges are listed in the error if a name is wrong."""
        lines: list[str] = []
        if type is not None:
            code = effects.check_type(slot, type)
            lines.append(f"/fx/{slot}/type {code}")
        else:
            code = console.tokens(f"/fx/{slot}")[0]
        for side, text in (("l", source_left), ("r", source_right)):
            if text is not None:
                if slot > 4:
                    raise X32Error("Effect slots 5-8 are insert effects and have no source setting.")
                lines.append(f"/fx/{slot}/source/{side} {_fx_source(text)}")
        for ref, value in (params or {}).items():
            if code not in effects.PARAMS:
                raise X32Error(f"Effect type {code} has no parameter table; use x32_write.")
            p = effects.find_param(code, ref)
            lines.append(f"/fx/{slot}/par/{p.number:02d} {effects.to_token(p, value)}")
        if not lines:
            return fx_state(slot)
        result = console.write(lines, f"Effect {slot}" + (f" {code}" if type else ""))
        return {**result, "state": fx_state(slot)}

    def _fx_source(text: str) -> str:
        key = re.sub(r"[\s_-]+", "", text.upper())
        if key in ("INS", "INSERT"):
            return "INS"
        if key in ("M/C", "MONO", "M", "MC"):
            return "M/C"
        if key in FX_SOURCES:
            return key
        try:
            strip = parse_strip(text, "bus")
            return f"MIX{strip.index}"
        except X32Error:
            raise X32Error(f"Effect source {text!r} is not one of: {', '.join(FX_SOURCES)} (or 'bus N').") from None

    @mcp.tool()
    def x32_copy_strip(
        source: str,
        targets: list[str],
        sections: Annotated[list[Literal["eq", "gate", "dynamics", "preamp", "delay", "sends", "mix", "groups"]],
                            Field(description="'mix' copies on/mute, fader, pan and LR/mono assignment. Inserts "
                                  "cannot be copied (an effect input belongs to one strip)")],
    ) -> dict[str, Any]:
        """Copy chosen settings from one strip to others of the same kind (the source is not moved or changed).
        Stereo-linked targets also change their partner. Name, colour and input source are never copied."""
        src = parse_strip(source)
        found = [t for t in strips_of(targets) if t != src]
        if any(t.kind != src.kind for t in found):
            raise X32Error(f"Source and targets must be the same kind of strip ({src.kind}).")
        nodes = [n for section in sections for n in SECTIONS[section] if n in STRIP_NODES[src.kind]]
        if not nodes:
            raise X32Error(f"{src} has none of the sections {sections}.")
        lines = console.read_many(f"{src.path}/{n}" for n in nodes)
        out = []
        for t in found:
            for n in nodes:
                out.append(f"{t.path}/{n} {' '.join(parse_line(lines[f'{src.path}/{n}'])[1])}")
        names = strip_names(console, [src])
        return {**console.write(out, f"Copy {sections} from {src} to {', '.join(map(str, found))}"),
                "source": f"{src} ({names[src]})"}

