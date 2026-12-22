"""Reading the desk: overview, one strip in detail, search, meters, history, undo and snapshots.

Also holds the small helpers (level law, field tables, names) that the other tool modules share.
"""

from __future__ import annotations

import math
import re
import struct
import time
import unicodedata
from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from .. import scenes
from ..console import Console
from ..nodes import STRIP_COUNT, STRIP_NODES, strip_nodes
from ..osc import X32Error
from ..strips import Strip, parse_strip
from ..values import parse_line, to_number, unquote

READ = ToolAnnotations(read_only_hint=True)
INPUTS = ("ch", "auxin", "fxrtn")  # strips that take a source and send to buses
KIND_LABEL = {"ch": "ch", "auxin": "aux", "fxrtn": "fx", "bus": "bus", "mtx": "mtx", "main": "main", "dca": "dca"}
ALL_KINDS = tuple(KIND_LABEL)

# ---- level law --------------------------------------------------------------------------------------------------


def db_to_pos(db: float) -> float:
    """Fader/send position 0..1 for a level in dB (the console's four-segment law)."""
    if db <= -90:
        return 0.0
    if db < -60:
        return (db + 90) / 480
    if db < -30:
        return (db + 70) / 160
    if db < -10:
        return (db + 50) / 80
    return (min(db, 10) + 30) / 40


def pos_to_db(pos: float) -> float:
    if pos >= 0.5:
        return pos * 40 - 30
    if pos >= 0.25:
        return pos * 80 - 50
    if pos >= 0.0625:
        return pos * 160 - 70
    return pos * 480 - 90 if pos > 0 else -math.inf


def level_of(token: str) -> float:
    """dB of a level token ('-5.0', '-oo') with -inf for off."""
    value = to_number(token)
    if value is None:
        raise X32Error(f"Expected a level in dB, the console returned {token!r}.")
    return value


def fmt_db(db: float) -> str:
    return "-oo" if db <= -90 else f"{db:+.1f}"


# ---- field tables: (friendly name, leaf name) in node order ------------------------------------------------------

BOOLS = {"on", "invert", "hpon", "auto", "st", "mono", "panFollow"}
STRINGS = {"type", "mode", "pos", "sel", "group"}
PREAMP = (("trim_db", "trim"), ("polarity_invert", "invert"), ("low_cut", "hpon"), ("low_cut_slope_db_oct", "hpslope"),
          ("low_cut_hz", "hpf"))
DELAY = (("delay_on", "on"), ("delay_ms", "time"))
GATE = (("on", "on"), ("mode", "mode"), ("threshold_db", "thr"), ("range_db", "range"), ("attack_ms", "attack"),
        ("hold_ms", "hold"), ("release_ms", "release"), ("key_source", "keysrc"))
DYN = (("on", "on"), ("mode", "mode"), ("detect", "det"), ("envelope", "env"), ("threshold_db", "thr"),
       ("ratio", "ratio"), ("knee", "knee"), ("makeup_db", "mgain"), ("attack_ms", "attack"), ("hold_ms", "hold"),
       ("release_ms", "release"), ("position", "pos"), ("key_source", "keysrc"), ("mix_pct", "mix"), ("auto", "auto"))
DYN_NO_KEY = tuple(f for f in DYN if f[1] != "keysrc")  # matrices and main
KEY_FILTER = (("key_filter_on", "on"), ("key_filter_type", "type"), ("key_filter_hz", "f"))
INSERT = (("on", "on"), ("position", "pos"), ("effect", "sel"))
MIX = (("on", "on"), ("fader_db", "fader"), ("lr", "st"), ("pan", "pan"), ("mono", "mono"), ("mono_level_db", "mlevel"))
PREAMP_FIELDS = {"ch": PREAMP, "auxin": PREAMP[:2], "mtx": PREAMP[1:2]}
AUTOMIX = (("group", "group"), ("weight_db", "weight"))
EQ_BAND = (("type", "type"), ("freq_hz", "f"), ("gain_db", "g"), ("q", "q"))
MIX_FIELDS = {"ch": MIX, "auxin": MIX, "fxrtn": MIX, "bus": MIX, "mtx": MIX[:2], "main": (*MIX[:2], ("pan", "pan")), "dca": MIX[:2]}
SEND_COUNT = {"ch": 16, "auxin": 16, "fxrtn": 16, "bus": 6, "main": 6}


def value_of(leaf: str, token: str) -> Any:
    """A node token as JSON: ON/OFF as bool for switches, '-oo' kept, numbers as numbers, quotes removed."""
    if leaf in BOOLS:
        return token == "ON"
    if token.startswith('"'):
        return unquote(token).strip()
    if leaf in STRINGS:
        return token
    number = to_number(token)
    if number is None:
        return token
    if math.isinf(number):
        return "-oo"
    return int(number) if re.fullmatch(r"[+-]?\d+", token) else number


def named(tokens: list[str], spec: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    return {name: value_of(leaf, tok) for (name, leaf), tok in zip(spec, tokens, strict=False)}


def key_name(index: int) -> str:
    """Dynamics/gate key source (0 = own signal, 1-32 ch, 33-40 aux, 41-48 fx return, 49-64 bus)."""
    if index == 0:
        return "self"
    kind, base = ("ch", 0) if index <= 32 else ("auxin", 32) if index <= 40 else ("fxrtn", 40) if index <= 48 else ("bus", 48)
    return str(Strip(kind, index - base))


def key_index(text: str) -> int:
    if text.strip().lower() in ("self", "off", "none"):
        return 0
    strip = parse_strip(text, "ch", "auxin", "fxrtn", "bus")
    return strip.flat + 1


# ---- inputs of channels ------------------------------------------------------------------------------------------


def source_name(index: int) -> str:
    if index == 0:
        return "OFF"
    if index <= 32:
        return f"In{index:02d}"
    if index <= 38:
        return f"Aux{index - 32}"
    if index <= 40:
        return ("USB L", "USB R")[index - 39]
    if index <= 48:
        return f"Fx{(index - 41) // 2 + 1}{'LR'[(index - 41) % 2]}"
    return f"Bus{index - 48:02d}"


SOURCE_NAMES = [source_name(i) for i in range(65)]


def parse_source(source: str | int) -> int:
    text = re.sub(r"[\s_-]+", "", str(source).lower())
    if text.isdigit() and int(text) <= 64 and not str(source).lower().startswith(("in", "aux", "bus")):
        return int(text)
    if text in ("off", "none"):
        return 0
    for prefix, base, count in (("in", 0, 32), ("input", 0, 32), ("aux", 32, 6), ("bus", 48, 16)):
        if (m := re.fullmatch(prefix + r"(\d+)", text)) and 1 <= int(m[1]) <= count:
            return base + int(m[1])
    if text in ("usbl", "usbr"):
        return 39 + (text == "usbr")
    if (m := re.fullmatch(r"fx(\d)([lr])", text)) and 1 <= int(m[1]) <= 4:
        return 41 + (int(m[1]) - 1) * 2 + (m[2] == "r")
    raise X32Error(f"Unknown input source {source!r}. Valid: {', '.join(SOURCE_NAMES)} (or the number 0-64).")


OUTPUT_SOURCES = [
    "OFF", "Main L", "Main R", "M/C", *(f"MixBus {i:02d}" for i in range(1, 17)), *(f"Matrix {i}" for i in range(1, 7)),
    *(f"DirectOut Ch {i:02d}" for i in range(1, 33)), *(f"DirectOut Aux {i}" for i in range(1, 9)),
    *(f"DirectOut FX {i}{side}" for i in range(1, 5) for side in "LR"), "Monitor L", "Monitor R", "Talkback",
]


def output_source_name(index: int) -> str:
    return OUTPUT_SOURCES[index] if 0 <= index < len(OUTPUT_SOURCES) else str(index)


# ---- bitmaps ('%00000101': the rightmost digit is bit 0 = DCA 1 / mute group 1) --------------------------------------


def bits_to_list(token: str, width: int) -> list[int]:
    bits = token.lstrip("%").zfill(width)
    return [i + 1 for i in range(width) if bits[width - 1 - i] == "1"]


def list_to_bits(items: list[int], width: int) -> str:
    return "%" + "".join("1" if i in items else "0" for i in range(width, 0, -1))


# ---- strips ------------------------------------------------------------------------------------------------------


def strips_of(texts: list[str], *allowed: str) -> list[Strip]:
    if not texts:
        raise X32Error("No strips given.")
    found = list(dict.fromkeys(parse_strip(t, *allowed) for t in texts))
    return found


def on_path(strip: Strip) -> str:
    return f"{strip.path}/on" if strip.kind == "dca" else f"{strip.path}/mix/on"


def fader_path(strip: Strip) -> str:
    return f"{strip.path}/fader" if strip.kind == "dca" else f"{strip.path}/mix/fader"


def mix_node(strip: Strip) -> str:
    return strip.path if strip.kind == "dca" else f"{strip.path}/mix"


def all_strips(kinds: tuple[str, ...] = ALL_KINDS) -> list[Strip]:
    return [Strip(k, i) for k in kinds for i in range(1, (2 if k == "main" else STRIP_COUNT[k]) + 1)]


def strip_names(console: Console, strips: list[Strip]) -> dict[Strip, str]:
    lines = console.read_many(f"{s.path}/config" for s in strips)
    return {s: unquote(parse_line(lines[f"{s.path}/config"])[1][0]).strip() for s in strips}


def describe(strip: Strip, names: dict[Strip, str]) -> str:
    name = names.get(strip, "")
    return f"{strip} ({name})" if name else str(strip)


def pair_of(strip: Strip) -> int:
    return (strip.index - 1) // 2  # index of the stereo link of this strip


def link_state(console: Console, strip: Strip) -> bool:
    node = {"ch": "chlink", "auxin": "auxlink", "fxrtn": "fxlink", "bus": "buslink", "mtx": "mtxlink"}.get(strip.kind)
    return bool(node) and console.tokens(f"/config/{node}")[pair_of(strip)] == "ON"


# ---- tools -------------------------------------------------------------------------------------------------------


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def _blob(console: Console, meter: int, *args: int) -> list[float]:
    request = f"/meters/{meter}"
    reply = console.link.query("/meters", request, *args, reply=request)
    blob = reply[0] if reply else b""
    if not isinstance(blob, bytes) or len(blob) < 4:
        raise X32Error(f"The console sent no data for {request}.")
    (count,) = struct.unpack_from("<i", blob, 0)
    if count < 0 or len(blob) < 4 + 4 * count:
        raise X32Error(f"Meter reply for {request} is malformed ({count} values, {len(blob)} bytes).")
    return list(struct.unpack_from(f"<{count}f", blob, 4))


def _db(linear: float) -> float:
    return 20 * math.log10(linear) if linear > 1e-5 else -math.inf


def _no_inf(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _no_inf(v) for k, v in value.items()}
    return "-oo" if isinstance(value, float) and math.isinf(value) else value


def register(mcp: Any, console: Console) -> None:
    @mcp.tool(annotations=READ)
    def x32_overview(
        sections: Annotated[list[Literal["console", "strips", "routing", "scene", "effects"]] | None, Field(
            description="What to include; default console, strips, scene. 'strips' is the biggest part.")] = None,
        kinds: Annotated[list[Literal["ch", "auxin", "fxrtn", "bus", "mtx", "main", "dca"]] | None, Field(
            description="Limit 'strips' to these kinds (default all).")] = None,
    ) -> dict[str, Any]:
        """Console model and firmware, a compact line per strip (name, colour, on/muted, fader dB, source, stereo
        link, LR/mono assignment, DCAs and mute groups), routing blocks and output patch, current scene, effects."""
        sections = sections or ["console", "strips", "scene"]
        out: dict[str, Any] = {}
        if "console" in sections:
            info = console.link.query("/xinfo")
            out["console"] = dict(zip(("ip", "name", "model", "firmware"), info, strict=False))
        if "strips" in sections:
            out["strips"] = _strip_lines(kinds or ALL_KINDS)
        if "scene" in sections:
            slot = scenes.current_scene(console)
            out["scene"] = {"current": slot}
            if slot is not None:
                tokens = console.tokens(f"/-show/showfile/scene/{slot:03d}")
                out["scene"].update(name=unquote(tokens[0]), notes=unquote(tokens[1]))
        if "routing" in sections:
            out["routing"] = _routing_summary()
        if "effects" in sections:
            fx = {}
            for i in range(1, 9):
                row: dict[str, Any] = {"type": console.tokens(f"/fx/{i}")[0]}
                if i <= 4:
                    row["source"] = console.tokens(f"/fx/{i}/source")
                fx[f"fx {i}"] = row
            out["effects"] = fx
        return out

    def _strip_lines(kinds: tuple[str, ...]) -> dict[str, list[str]]:
        strips = all_strips(tuple(kinds))
        paths = [p for s in strips for p in (f"{s.path}/config", mix_node(s)) + (
            (f"{s.path}/grp",) if "grp" in STRIP_NODES[s.kind] else ())]
        paths += [f"/config/{n}" for n in ("chlink", "auxlink", "fxlink", "buslink", "mtxlink")]
        lines = console.read_many(paths)
        links = {k: parse_line(lines[f"/config/{n}"])[1] for k, n in
                 (("ch", "chlink"), ("auxin", "auxlink"), ("fxrtn", "fxlink"), ("bus", "buslink"), ("mtx", "mtxlink"))}
        out: dict[str, list[str]] = {}
        for s in strips:
            config = parse_line(lines[f"{s.path}/config"])[1]
            mix = parse_line(lines[mix_node(s)])[1]
            parts = [str(s.index), f'"{unquote(config[0]).strip()}"', config[2], "on" if mix[0] == "ON" else "MUTED",
                     f"{fmt_db(level_of(mix[1]))}dB"]
            if s.kind in ("ch", "auxin"):
                parts.append(f"src={source_name(int(config[3]))}")
            if s.kind in links and links[s.kind][pair_of(s)] == "ON":
                parts.append(f"link={pair_of(s) * 2 + 1}-{pair_of(s) * 2 + 2}")
            if s.kind in ("ch", "auxin", "fxrtn", "bus"):
                if mix[2] == "ON":
                    parts.append("->LR")
                if mix[4] == "ON":
                    parts.append("->M")
                grp = parse_line(lines[f"{s.path}/grp"])[1]
                if dcas := bits_to_list(grp[0], 8):
                    parts.append("dca=" + ",".join(map(str, dcas)))
                if groups := bits_to_list(grp[1], 6):
                    parts.append("mg=" + ",".join(map(str, groups)))
            out.setdefault(KIND_LABEL[s.kind], []).append(" ".join(parts))
        return out

    def _routing_summary() -> dict[str, Any]:
        blocks = {n: console.tokens(f"/config/routing/{n}") for n in ("IN", "AES50A", "AES50B", "CARD", "OUT", "PLAY")}
        outputs = {}
        for group, count in (("main", 16), ("aux", 6), ("p16", 16), ("aes", 2), ("rec", 2)):
            lines = console.read_many(f"/outputs/{group}/{n:02d}" for n in range(1, count + 1))
            for n in range(1, count + 1):
                t = parse_line(lines[f"/outputs/{group}/{n:02d}"])[1]
                outputs[f"{group} {n}"] = f"{output_source_name(int(t[0]))} {t[1]}"
        return {"record_or_play": console.tokens("/config/routing")[0], "blocks": blocks, "outputs": outputs}

    @mcp.tool(annotations=READ)
    def x32_strip(strip: str) -> dict[str, Any]:
        """Everything about one strip with named values: config, fader, assignment, preamp, delay, gate, dynamics, EQ
        bands (freq Hz, gain dB, Q), insert, DCA and mute groups, active sends with bus names. Strip like 'ch 5'."""
        s = parse_strip(strip)
        lines = console.read_many(strip_nodes(s.kind, s.index))
        tok = {p: parse_line(line)[1] for p, line in lines.items()}

        def node(name: str) -> list[str]:
            return tok[f"{s.path}/{name}" if name else s.path]

        config = node("config")
        out: dict[str, Any] = {"strip": str(s), "name": unquote(config[0]).strip(), "icon": int(config[1]), "color": config[2]}
        if s.kind in ("ch", "auxin"):
            out["source"] = source_name(int(config[3]))
        out.update(named(tok[mix_node(s)], MIX_FIELDS[s.kind]))
        if s.kind in ("ch", "auxin", "fxrtn", "bus", "mtx"):
            out["linked"] = link_state(console, s)
        if "grp" in STRIP_NODES[s.kind]:
            grp = node("grp")
            out["dca"], out["mute_groups"] = bits_to_list(grp[0], 8), bits_to_list(grp[1], 6)
        if s.kind in PREAMP_FIELDS:
            out["preamp"] = named(node("preamp"), PREAMP_FIELDS[s.kind])
        if s.kind == "ch":
            out["delay"] = named(node("delay"), DELAY)
            out["gate"] = _keyed(named(node("gate"), GATE), node("gate/filter"))
        if "dyn" in STRIP_NODES[s.kind]:
            out["dynamics"] = _keyed(named(node("dyn"), DYN if s.kind in ("ch", "bus") else DYN_NO_KEY), node("dyn/filter"))
            out["insert"] = named(node("insert"), INSERT)
        if "eq" in STRIP_NODES[s.kind]:
            bands = [{"band": b, **named(node(f"eq/{b}"), EQ_BAND)} for b in range(1, 7) if f"{s.path}/eq/{b}" in tok]
            out["eq"] = {"on": node("eq")[0] == "ON", "bands": bands}
        if s.kind == "ch" and s.index <= 8:
            out["automix"] = named(node("automix"), AUTOMIX)
        if (count := SEND_COUNT.get(s.kind)) is not None:
            out["sends"] = _sends(s, count, tok)
        if s.kind == "ch":
            out["headamp"] = _headamp(s.index - 1)
        return out

    def _keyed(section: dict[str, Any], filter_tokens: list[str]) -> dict[str, Any]:
        if isinstance(section.get("key_source"), int):
            section["key_source"] = key_name(section["key_source"])
        return {**section, **named(filter_tokens, KEY_FILTER)}

    def _headamp(channel: int) -> Any:
        try:
            return console.link.query(f"/-ha/{channel:02d}/index")[0]
        except X32Error:
            return None

    def _sends(s: Strip, count: int, tok: dict[str, list[str]]) -> list[str]:
        kind, label = ("mtx", "mtx") if s.kind in ("bus", "main") else ("bus", "bus")
        dests = [Strip(kind, i) for i in range(1, count + 1)]
        names = strip_names(console, dests)
        rows = []
        for i, dest in enumerate(dests, 1):
            t = tok[f"{s.path}/mix/{i:02d}"]
            level = level_of(t[1])
            if level > -90:
                extra = f" pan={t[2]} tap={t[3]}" if len(t) > 3 else ""
                rows.append(f"{label} {i} ({names[dest]}) {'on' if t[0] == 'ON' else 'OFF'} {fmt_db(level)}dB{extra}")
        return rows or ["no send has a level"]

    @mcp.tool(annotations=READ)
    def x32_find(
        query: Annotated[str, Field(description="Part of a name; all words must match. Case and accents are ignored.")],
        kinds: list[Literal["ch", "auxin", "fxrtn", "bus", "mtx", "main", "dca"]] | None = None,
    ) -> list[dict[str, Any]]:
        """Find strips by name (case- and accent-insensitive), e.g. 'kick' or 'voz lider'. Returns strip, name, colour,
        on/off and fader dB."""
        words = _fold(query).split()
        strips = all_strips(tuple(kinds or ALL_KINDS))
        lines = console.read_many(p for s in strips for p in (f"{s.path}/config", mix_node(s)))
        found = []
        for s in strips:
            config = parse_line(lines[f"{s.path}/config"])[1]
            name = unquote(config[0]).strip()
            if all(w in _fold(name) for w in words):
                mix = parse_line(lines[mix_node(s)])[1]
                found.append({"strip": str(s), "name": name, "color": config[2], "on": mix[0] == "ON",
                              "fader_db": value_of("fader", mix[1])})
        return found

    @mcp.tool(annotations=READ)
    def x32_history(limit: Annotated[int, Field(ge=1, le=200)] = 20) -> list[dict[str, Any]]:
        """Recent changes made through this server, newest first: id, time, label, whether it can be undone or already
        was, and how many console values it covers."""
        return [{"id": e["id"], "time": e["time"], "label": e["label"], "undoable": e["undoable"] and bool(e["before"]),
                 "undone": e["undone"], "values": len(e["before"])} for e in console.history(limit)]

    @mcp.tool()
    def x32_undo(change_id: Annotated[str | None, Field(description="From x32_history; default the newest.")] = None,
                 ) -> dict[str, Any]:
        """Restore the values from before one change (default the newest change not yet undone). Reports problems and
        whether it overwrote later changes of the same values."""
        return console.undo(change_id)

    @mcp.tool()
    def x32_snapshot(name: Annotated[str, Field(description="Short label for the backup file")]) -> dict[str, str]:
        """Save a full backup of the audio state (about 2100 values) to a file. Takes about a second."""
        return {"snapshot": console.save_snapshot(name)}

    @mcp.tool(annotations=READ)
    def x32_list_snapshots() -> list[str]:
        """Snapshot ids, newest first."""
        return console.list_snapshots()

    @mcp.tool()
    def x32_restore_snapshot(snapshot_id: str) -> dict[str, Any]:
        """Put the whole desk back to a snapshot. First saves a new snapshot of the present state, mutes the channel
        strips (ch, aux, fx returns) that differ while changing, and verifies. Undo with x32_undo."""
        target = console.load_snapshot(snapshot_id)
        current = console.take_state()
        safety = console.save_snapshot(f"before-restore-{snapshot_id}", current)
        differing = {m[0] for p in target if current.get(p) != target[p]
                     if (m := re.match(r"/(ch|auxin|fxrtn)/\d\d", p))}
        result = console.change_state(target, f"Restore snapshot {snapshot_id}", sorted(differing))
        return {**result, "safety_snapshot": safety, "muted_while_changing": len(differing)}

    @mcp.tool(annotations=READ)
    def x32_meters(
        sections: list[Literal["inputs", "aux_fx", "buses", "matrices", "main"]] | None = None,
        strips: Annotated[list[str] | None, Field(description="Also give pre-fade, gate, dynamics and post-fade for "
                                                  "these strips (any kind but DCA).")] = None,
        seconds: Annotated[float, Field(ge=0.05, le=5, description="Sampling window; peaks are reported.")] = 0.5,
        min_db: Annotated[float, Field(description="Hide levels below this.")] = -70.0,
    ) -> dict[str, Any]:
        """Meter levels in dB (0 = digital full scale) as peaks over a short window, labelled with strip names, plus
        gate and dynamics gain reduction (dB, only when below -1)."""
        wanted = set(sections or ["inputs", "buses", "main"])
        names = strip_names(console, all_strips(("ch", "auxin", "fxrtn", "bus", "mtx")))
        deadline = time.monotonic() + seconds
        samples: dict[str, list[list[float]]] = {}
        detail = [parse_strip(t) for t in strips or []]
        if any(d.kind == "dca" for d in detail):
            raise X32Error("DCAs have no meters.")
        detail_samples: dict[Strip, list[list[float]]] = {d: [] for d in detail}
        while True:
            for meter, needed in ((1, "inputs" in wanted), (0, "aux_fx" in wanted),
                                  (2, bool(wanted & {"buses", "matrices", "main"}))):
                if needed:
                    values = _blob(console, meter)
                    if len(values) != {0: 70, 1: 96, 2: 49}[meter]:
                        raise X32Error(f"Meter block {meter} has {len(values)} values; layout not as documented.")
                    samples.setdefault(str(meter), []).append(values)
            for d in detail:
                detail_samples[d].append(_blob(console, 6, d.flat))
            if time.monotonic() >= deadline:
                break
        out: dict[str, Any] = {"window_s": seconds, "samples": max(map(len, samples.values()), default=0)}

        def peak(meter: str, index: int) -> float:
            return max(v[index] for v in samples[meter])

        def trough(meter: str, index: int) -> float:
            return min(v[index] for v in samples[meter])

        def levels(items: list[tuple[str, float]]) -> dict[str, float]:
            shown = {k: round(_db(v), 1) for k, v in items if _db(v) >= min_db}
            return shown

        def reduction(items: list[tuple[str, float]]) -> dict[str, float]:
            return {k: round(_db(v), 1) for k, v in items if _db(v) < -1}

        if "inputs" in wanted:
            labels = [describe(Strip("ch", i), names) for i in range(1, 33)]
            out["inputs"] = levels([(labels[i], peak("1", i)) for i in range(32)])
            out["gate_reduction_db"] = reduction([(labels[i], trough("1", 32 + i)) for i in range(32)])
            out["dynamics_reduction_db"] = reduction([(labels[i], trough("1", 64 + i)) for i in range(32)])
        if "aux_fx" in wanted:
            rows = [(describe(Strip("auxin", i), names), peak("0", 31 + i)) for i in range(1, 9)]
            rows += [(describe(Strip("fxrtn", i), names), peak("0", 39 + i)) for i in range(1, 9)]
            out["aux_fx_returns"] = levels(rows)
        if wanted & {"buses", "matrices", "main"}:
            if "buses" in wanted:
                out["buses"] = levels([(describe(Strip("bus", i), names), peak("2", i - 1)) for i in range(1, 17)])
                out["bus_dynamics_reduction_db"] = reduction(
                    [(describe(Strip("bus", i), names), trough("2", 24 + i)) for i in range(1, 17)])
            if "matrices" in wanted:
                out["matrices"] = levels([(describe(Strip("mtx", i), names), peak("2", 15 + i)) for i in range(1, 7)])
            if "main" in wanted:
                out["main"] = levels([("main L", peak("2", 22)), ("main R", peak("2", 23)), ("mono", peak("2", 24))])
                out["main_dynamics_reduction_db"] = reduction(
                    [("main LR", trough("2", 47)), ("mono", trough("2", 48))])
        if detail:
            out["detail"] = {describe(d, names): {
                "pre_fader_db": round(_db(max(v[0] for v in vs)), 1),
                "gate_gain_db": round(_db(min(v[1] for v in vs)), 1),
                "dynamics_gain_db": round(_db(min(v[2] for v in vs)), 1),
                "post_fader_db": round(_db(max(v[3] for v in vs)), 1)} for d, vs in detail_samples.items()}
            out["detail"] = _no_inf(out["detail"])
        return _no_inf(out)
