"""A simulated X32 on UDP 127.0.0.1, reproducing what was measured on a real desk (firmware 4.06).

Everything is held as node text tokens, like the real console's `/node` replies. Test controls: `drop_every`,
`silent`, `noise`, `writes` (every received write, in order), `commands`, and `inject`.
"""

from __future__ import annotations

import copy
import math
import re
import socket
import struct
import threading
from dataclasses import dataclass
from typing import Any, Self

from x32_mcp import nodes
from x32_mcp.osc import decode, encode

COLORS = ("OFF", "RD", "GN", "YE", "BL", "MG", "CY", "WH", "OFFi", "RDi", "GNi", "YEi", "BLi", "MGi", "CYi", "WHi")
EQ_TYPES = ("LCut", "LShv", "PEQ", "VEQ", "HShv", "HCut")
FILTERS = ("LC6", "LC12", "HC6", "HC12", "1.0", "2.0", "3.0", "5.0", "10.0")
INSERT_SELS = ("OFF", *(f"FX{i}{s}" for i in range(1, 9) for s in "LR"), *(f"AUX{i}" for i in range(1, 7)))
RATIOS = ("1.1", "1.3", "1.5", "2.0", "2.5", "3.0", "4.0", "5.0", "7.0", "10", "20", "100")
SEND_TYPES = ("IN/LC", "<-EQ", "EQ->", "PRE", "POST", "GRP")
# What a pair flag copies from the odd strip, and what a later write to a linked strip mirrors.
_LINK_COPIED = ("gate", "dyn", "eq", "grp", "mix")
_NOT_MIRRORED = {"name", "icon", "source", "pan"}
_STRIP = re.compile(r"^/(ch|auxin|fxrtn|bus|mtx)/(\d\d)(/.*)?$")
_TOKEN = re.compile(r'"[^"]*"|\S+')
_META = ("/-show", "/-stat", "/-ha")


# ---- fader law (protocol appendix) -------------------------------------------------------------

def float_to_db(f: float) -> float:
    if f >= 0.5:
        return f * 40 - 30
    if f >= 0.25:
        return f * 80 - 50
    if f >= 0.0625:
        return f * 160 - 70
    return f * 480 - 90


def db_to_float(db: float) -> float:
    if db <= -90:
        return 0.0
    if db < -60:
        return (db + 90) / 480
    if db < -30:
        return (db + 70) / 160
    if db < -10:
        return (db + 50) / 80
    return (db + 30) / 40


def _parse_number(token: str) -> float | None:
    if token == "-oo":
        return -math.inf
    if m := re.fullmatch(r"([+-]?\d+)k(\d*)", token):
        return float(f"{m[1]}.{m[2] or 0}") * 1000
    try:
        return float(token)
    except ValueError:
        return None


def _db_text(db: float) -> str:
    """Level as text after the console's 1024-step quantisation and 0.1 dB display."""
    step = round(db_to_float(min(db, 10.0)) * 1023)
    if step == 0:
        return "-oo"
    value = round(float_to_db(step / 1023), 1)
    return "0.0" if value == 0 else f"{value:+.1f}"


def _freq_text(hz: float) -> str:
    if hz < 1000:
        return f"{hz:.1f}"
    rounded = round(hz / 10) * 10
    return f"{rounded // 1000}k{rounded % 1000 // 10:02d}"


# ---- node model --------------------------------------------------------------------------------

@dataclass(frozen=True)
class Field:
    name: str
    kind: str  # onoff enum db str int num bits raw
    lo: float = 0
    hi: float = 0
    values: tuple[str, ...] = ()
    fmt: str = ""  # int: "" or "+d"; num: "f1" "+f1" "f2" "gain" "freq" "q"
    step: float = 0

    def normalise(self, token: str) -> str | None:
        """The text the console would show for this value, or None when it ignores the value."""
        kind = self.kind
        if kind == "raw":
            return token
        if kind == "onoff":
            return {"ON": "ON", "1": "ON", "OFF": "OFF", "0": "OFF"}.get(token.upper())
        if kind == "enum":
            return token if token in self.values else None
        if kind == "str":
            return '"' + (token[1:-1] if token.startswith('"') and token.endswith('"') and len(token) > 1
                          else token.strip('"'))[:12] + '"'
        if kind == "bits":
            return token if re.fullmatch(r"%[01]+", token) else None
        number = _parse_number(token)
        if number is None or math.isnan(number):
            return None
        if kind == "db":
            return "-oo" if number <= -90 else _db_text(number)
        number = min(max(number, self.lo), self.hi)
        if self.step:
            number = round(number / self.step) * self.step
        if kind == "int":
            return f"{round(number):+d}" if self.fmt == "+d" else str(round(number))
        if self.fmt == "freq":
            return _freq_text(number)
        if self.fmt == "gain":
            number = round(number * 4) / 4
            return f"{number:+.2f}" if abs(number) < 10 else f"{number:+.1f}"
        if self.fmt == "q":
            return f"{number:.1f}" if number < 9.95 else "10"
        return {"f1": f"{number:.1f}", "+f1": f"{number:+.1f}", "f2": f"{number:.2f}"}[self.fmt or "f1"]

    def render(self, token: str) -> str:
        return token.rjust(5) if self.kind == "db" else token

    def typed(self, token: str) -> Any:
        """Typed OSC value for a text token, or None if this field has no typed form."""
        if self.kind == "onoff":
            return int(token == "ON")
        if self.kind == "db":
            return 0.0 if token == "-oo" else db_to_float(float(token))
        if self.kind == "enum":
            return self.values.index(token)
        if self.kind == "str":
            return token.strip('"')
        number = _parse_number(token)
        if self.kind == "int" and number is not None:
            return (number - self.lo) / (self.hi - self.lo) if self.fmt == "+d" else int(number)
        if self.kind == "num" and number is not None:
            if self.fmt == "freq":
                return math.log(number / self.lo) / math.log(self.hi / self.lo)
            return (number - self.lo) / (self.hi - self.lo)
        return None

    def untyped(self, value: Any) -> str | None:
        """Text token for a typed OSC value."""
        if self.kind == "onoff" and isinstance(value, int):
            return "ON" if value else "OFF"
        if self.kind == "db" and isinstance(value, float):
            return self.normalise(f"{float_to_db(min(max(value, 0.0), 1.0)):.4f}")
        if self.kind == "enum" and isinstance(value, int) and 0 <= value < len(self.values):
            return self.values[value]
        if self.kind == "str" and isinstance(value, str):
            return self.normalise(f'"{value}"')
        if self.kind == "int" and isinstance(value, float) and self.fmt == "+d":
            return self.normalise(str(self.lo + value * (self.hi - self.lo)))
        if self.kind == "int" and isinstance(value, int):
            return self.normalise(str(value))
        if self.kind == "num" and isinstance(value, float):
            if self.fmt == "freq":
                return self.normalise(str(self.lo * (self.hi / self.lo) ** value))
            return self.normalise(str(self.lo + value * (self.hi - self.lo)))
        return None


@dataclass
class Node:
    fields: list[Field]
    tokens: list[str]
    readonly: bool = False


def _onoff(name: str) -> Field:
    return Field(name, "onoff")


_PAN = Field("pan", "int", -100, 100, fmt="+d")
_GAIN = Field("g", "num", -15, 15, fmt="gain")


def _db(name: str) -> Field:
    return Field(name, "db")


def _enum(name: str, *values: str) -> Field:
    return Field(name, "enum", values=values)


def _raw(count: int, names: tuple[str, ...] = ()) -> list[Field]:
    return [Field(names[i] if i < len(names) else f"v{i + 1}", "raw") for i in range(count)]


def _build() -> dict[str, Node]:
    state: dict[str, Node] = {}

    def put(path: str, fields: list[Field], tokens: list[str], readonly: bool = False) -> None:
        normal = [f.normalise(t) for f, t in zip(fields, tokens, strict=True)]
        assert None not in normal, (path, tokens)
        state[path] = Node(fields, normal, readonly)  # type: ignore[arg-type]

    def eq_band(kind: str, n: int) -> tuple[list[Field], list[str]]:
        six = kind in ("bus", "mtx", "main")
        fields = [_enum("type", *EQ_TYPES), Field("f", "num", 20, 20000, fmt="freq"), _GAIN,
                  Field("q", "num", 0.3, 10, fmt="q")]
        freqs = (80, 160, 320, 1000, 3200, 8000) if six else (82.5, 295.3, 1390, 6060)
        kinds = ("LShv", "PEQ", "PEQ", "PEQ", "PEQ", "HShv") if six else ("PEQ",) * 4
        return fields, [kinds[n - 1], str(freqs[n - 1]), "0", "2.0"]

    def strip(kind: str, index: int) -> None:
        base = nodes.strip_path(kind, index)
        for suffix in nodes.STRIP_NODES[kind]:
            path = f"{base}/{suffix}" if suffix else base
            if suffix == "":  # a DCA's own on and fader
                put(path, [_onoff("on"), _db("fader")], ["ON", "0.0"])
            elif suffix == "config":
                label = {"ch": f"Ch{index:02d}", "auxin": f"Aux{index}", "fxrtn": f"FxRtn{index}",
                         "bus": f"Bus{index:02d}", "mtx": f"Mtx{index}", "main": ("Main", "Mono")[index - 1 & 1],
                         "dca": f"DCA{index}"}[kind]
                fields = [Field("name", "str"), Field("icon", "int", 1, 74), _enum("color", *COLORS)]
                tokens = [f'"{label}"', "1", "WH"]
                if kind in ("ch", "auxin"):
                    fields.append(Field("source", "int", 0, 64))
                    tokens.append(str(index if kind == "ch" else 32 + index))
                put(path, fields, tokens)
            elif suffix == "delay":
                put(path, [_onoff("on"), Field("time", "num", 0.3, 500, fmt="f1")], ["OFF", "0.3"])
            elif suffix == "preamp":
                trim = Field("trim", "num", -18, 18, fmt="+f1")
                if kind == "ch":
                    put(path, [trim, _onoff("invert"), _onoff("hpon"), _enum("hpslope", "12", "18", "24"),
                               Field("hpf", "int", 20, 400)], ["+0.0", "OFF", "OFF", "24", "20"])
                elif kind == "auxin":
                    put(path, [trim, _onoff("invert")], ["+0.0", "OFF"])
                else:
                    put(path, [_onoff("invert")], ["OFF"])
            elif suffix == "gate":
                put(path, [_onoff("on"), _enum("mode", "GATE", "EXP2", "EXP3", "EXP4", "COMP"),
                           Field("thr", "num", -80, 0, fmt="f1"), Field("range", "num", 3, 60, fmt="f1"),
                           Field("attack", "int", 0, 120), Field("hold", "num", 0.02, 2000, fmt="f2"),
                           Field("release", "int", 5, 4000), Field("keysrc", "int", 0, 64)],
                    ["OFF", "GATE", "-80.0", "60.0", "0", "0.02", "5", "0"])
            elif suffix == "dyn":
                put(path, [_onoff("on"), _enum("mode", "COMP", "EXP"), _enum("det", "PEAK", "RMS"),
                           _enum("env", "LIN", "LOG"), Field("thr", "num", -60, 0, fmt="f1"),
                           _enum("ratio", *RATIOS), Field("knee", "int", 0, 5), Field("mgain", "num", 0, 24, fmt="f2"),
                           Field("attack", "int", 0, 120), Field("hold", "num", 0.02, 2000, fmt="f2"),
                           Field("release", "int", 5, 4000), _enum("pos", "PRE", "POST"),
                           Field("keysrc", "int", 0, 64), Field("mix", "int", 0, 100), _onoff("auto")],
                    ["OFF", "COMP", "PEAK", "LIN", "0.0", "3.0", "0", "0.00", "10", "0.02", "151", "POST", "0",
                     "100", "OFF"])
            elif suffix in ("gate/filter", "dyn/filter"):
                put(path, [_onoff("on"), _enum("type", *FILTERS), Field("f", "num", 20, 20000, fmt="freq")],
                    ["OFF", "3.0", "990.9"])
            elif suffix == "insert":
                put(path, [_onoff("on"), _enum("pos", "PRE", "POST"), _enum("sel", *INSERT_SELS)],
                    ["OFF", "POST", "OFF"])
            elif suffix == "eq":
                put(path, [_onoff("on")], ["OFF"])
            elif suffix.startswith("eq/"):
                put(path, *eq_band(kind, int(suffix[3:])))
            elif suffix == "mix":
                if kind in ("ch", "auxin", "fxrtn", "bus"):
                    put(path, [_onoff("on"), _db("fader"), _onoff("st"), _PAN, _onoff("mono"), _db("mlevel")],
                        ["OFF", "-oo", "ON", "+0", "OFF", "-oo"])
                elif kind == "main":
                    put(path, [_onoff("on"), _db("fader"), *([_PAN] if index == 1 else [])],
                        ["ON", "0.0", *(["+0"] if index == 1 else [])])
                else:
                    put(path, [_onoff("on"), _db("fader")], ["OFF", "-oo"])
            elif suffix.startswith("mix/"):
                fields = [_onoff("on"), _db("level")]
                tokens = ["OFF", "-oo"]
                if int(suffix[4:]) % 2:
                    fields += [_PAN, _enum("type", *SEND_TYPES), Field("tap", "int", 0, 5)]
                    tokens += ["+0", "POST", "0"]
                put(path, fields, tokens)
            elif suffix == "grp":
                put(path, [Field("dca", "bits"), Field("mute", "bits")], ["%00000000", "%000000"])
            elif suffix == "automix":
                put(path, [_enum("group", "OFF", "X", "Y"), Field("weight", "num", -12, 12, fmt="+f1")],
                    ["OFF", "+0.0"])
            else:
                raise AssertionError(f"no default for {path}")

    for kind in ("ch", "auxin", "fxrtn", "bus", "mtx", "dca"):
        for i in range(1, nodes.STRIP_COUNT[kind] + 1):
            strip(kind, i)
    strip("main", 1)
    strip("main", 2)

    for kind, link_path in nodes.LINK_NODE.items():
        count = nodes.STRIP_COUNT[kind] // 2
        put(link_path, [_onoff(f"{2 * i + 1}-{2 * i + 2}") for i in range(count)], ["OFF"] * count)
    put("/config/mute", [_onoff(str(i)) for i in range(1, 7)], ["OFF"] * 6)
    put("/config/linkcfg", [_onoff(n) for n in ("hadly", "eq", "dyn", "fdrmute")], ["ON"] * 4)
    plain = {"mono": ["LR+M", "OFF"], "solo": ["+0.0", "LRAFL", "0.0", "PFL", "AFL", "PFL", "OFF", "OFF", "ON", "-18",
                                               "OFF", "OFF", "ON", "0.0", "OFF", "OFF", "OFF"],
             "talk": ["OFF", "EXT"], "talk/A": ["-10.0", "OFF", "OFF", "%000000000000000000"],
             "talk/B": ["-10.0", "OFF", "OFF", "%000000000000000000"], "osc": ["-14.5", "84.3", "67.0", "F1", "PINK", "23"],
             "userrout/out": ["0"] * 48, "userrout/in": ["0"] * 32, "routing": ["REC"],
             "routing/IN": ["CARD1-8", "CARD9-16", "CARD17-24", "CARD25-32", "UIN1-4"],
             "routing/AES50A": ["OUT1-8", "OUT9-16", "OUT1-8", "OUT9-16", "P161-8", "P169-16"],
             "routing/AES50B": ["OUT1-8", "OUT9-16", "OUT1-8", "OUT9-16", "P161-8", "P169-16"],
             "routing/CARD": ["A1-8", "A9-16", "A17-24", "UOUT25-32"], "routing/OUT": ["A1-4", "A5-8", "A9-12", "UOUT37-40"],
             "routing/PLAY": ["CARD17-24", "AN1-8", "AN1-8", "AN1-8", "AUX1-4"],
             "tape": ["5.0", "5.0", "ON"], "amixenable": ["OFF", "OFF"], "dp48": ["%0000", "0", "AESA"],
             "dp48/assign": ["0"] * 48, "dp48/link": ["0"] * 24, "dp48/grpname": ['""'] * 12}
    for side in "ABC":
        plain[f"userctrl/{side}"] = ["WH"]
        plain[f"userctrl/{side}/enc"] = ['""'] * 4
        plain[f"userctrl/{side}/btn"] = ['""'] * 8
    for name, tokens in plain.items():
        put(f"/config/{name}", _raw(len(tokens)), tokens)

    types = ("HALL", "DLY", "PLAT", "RVRS", "GEQ2", "GEQ2", "TEQ", "TEQ")
    for i in range(1, 9):
        put(f"/fx/{i}", _raw(1), [types[i - 1]])
        if i <= 4:
            put(f"/fx/{i}/source", _raw(2), [f"MIX{8 + 2 * i - 1}", f"MIX{8 + 2 * i}"])
        put(f"/fx/{i}/par", _raw(64), ["0"] * 64)

    out = [_onoff("inv")]
    out_fields = [Field("src", "int", 0, 208), _enum("pos", "IN/LC", "PRE", "POST"), *out]
    for n in range(1, 17):
        put(f"/outputs/main/{n:02d}", out_fields, ["0", "POST", "OFF"])
        put(f"/outputs/main/{n:02d}/delay", [_onoff("on"), Field("time", "num", 0.3, 500, fmt="f1")], ["OFF", "0.3"])
        put(f"/outputs/p16/{n:02d}", out_fields, ["0", "POST", "OFF"])
        put(f"/outputs/p16/{n:02d}/iQ", _raw(4), ["A", "iQ12", "Linear", "0"])
    for n in range(1, 7):
        put(f"/outputs/aux/{n:02d}", out_fields, ["0", "POST", "OFF"])
    for kind in ("aes", "rec"):
        for n in (1, 2):
            put(f"/outputs/{kind}/{n:02d}", out_fields[:2], ["0", "POST"])
    for n in range(128):
        put(f"/headamp/{n:03d}", [Field("gain", "num", -12, 60, fmt="+f1", step=0.5), _onoff("phantom")], ["+0.0", "OFF"])

    put(nodes.SAFES_NODE, _raw(12), ['"SimShow"', *["0"] * 10, '"X32-Edit 3.00"'])
    put("/-show/prepos/current", [Field("current", "int", -1, 99)], ["-1"])
    for n in range(100):
        put(f"/-show/showfile/scene/{n:03d}", _raw(4, ("name", "notes", "safes", "valid")),
            ['""', '""', "%000000000", "0"], readonly=True)
    put("/-stat/osc/on", [_onoff("on")], ["OFF"])
    put("/-stat/selidx", [Field("selidx", "int", 0, 79)], ["0"])
    for n in range(40):
        put(f"/-ha/{n:02d}/index", [Field("index", "int", -1, 127)], [str(n if n < 32 else -1)])
    return state


@dataclass
class Scene:
    name: str
    notes: str
    safes: str
    state: dict[str, list[str]]


@dataclass
class Counters:
    packets: int = 0
    dropped: int = 0


class Simulator:
    """Use as `with Simulator() as sim:`; talk to `sim.host`, `sim.port`."""

    host = "127.0.0.1"

    def __init__(self) -> None:
        self.nodes = _build()
        self.scenes: dict[int, Scene] = {}
        self.drop_every = 0  # drop every Nth received packet (0 = none)
        self.silent = False  # ignore everything
        self.noise: list[tuple[str, tuple[Any, ...]]] = []  # packets sent before every real reply (stale replies)
        self.writes: list[str] = []  # every received write line, in order: '/ ,s' lines and typed sets
        self.commands: list[tuple[str, tuple[Any, ...]]] = []  # /copy /save /load /delete /rename
        self.counters = Counters()
        self.lock = threading.RLock()
        self._peer: tuple[str, int] | None = None
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind((self.host, 0))
        self._sock.settimeout(0.05)
        self.port: int = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, name="x32-sim", daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(2)
        self._sock.close()

    # ---- test access -----------------------------------------------------------------------

    def tokens(self, path: str) -> list[str]:
        with self.lock:
            return list(self.nodes[_norm(path)].tokens)

    def line(self, path: str) -> str:
        """The node text line the console would send for a node or a leaf."""
        with self.lock:
            return self._text(path) or ""

    def set(self, line: str) -> None:
        """Apply a text line with full console behaviour, without logging it (test arrangement)."""
        with self.lock:
            self._write_line(line)

    def canonical(self, line: str) -> str:
        """The text the console would show for a node line once applied (spacing and number style), unchanged state."""
        path, _, rest = line.strip().partition(" ")
        node_path, _ = self._resolve(path) or (_norm(path), None)
        with self.lock:
            node = self.nodes[node_path]
            tokens = list(node.tokens)
            for i, token in enumerate(_TOKEN.findall(rest)[: len(tokens)]):
                tokens[i] = node.fields[i].normalise(token) or tokens[i]
            return " ".join([node_path, *(f.render(t) for f, t in zip(node.fields, tokens, strict=True))])

    def inject(self, address: str, *args: Any) -> None:
        """Send an unsolicited packet to the last client."""
        if self._peer:
            self._sock.sendto(encode(address, *args), self._peer)

    def dump(self) -> dict[str, list[str]]:
        """Copy of every node's tokens, for comparing whole states."""
        with self.lock:
            return {p: list(n.tokens) for p, n in self.nodes.items()}

    def add_scene(self, slot: int, name: str, notes: str = "") -> None:
        """Store the current mix as a scene without going through the network."""
        with self.lock:
            self._dataset("/save", ["scene", slot, name, notes])

    # ---- text reads ------------------------------------------------------------------------

    def _resolve(self, path: str) -> tuple[str, int | None] | None:
        path = _norm(path)
        if path in self.nodes:
            return path, None
        parent, _, last = path.rpartition("/")
        if parent in self.nodes:
            for i, f in enumerate(self.nodes[parent].fields):
                if f.name == last:
                    return parent, i
        return None

    def _text(self, path: str) -> str | None:
        found = self._resolve(path)
        if found is None:
            return None
        node_path, idx = found
        node = self.nodes[node_path]
        if idx is not None:
            return f"{_norm(path)} {node.tokens[idx]}"
        return " ".join([node_path, *(f.render(t) for f, t in zip(node.fields, node.tokens, strict=True))])

    # ---- writes ----------------------------------------------------------------------------

    def _write_line(self, line: str) -> None:
        path, _, rest = line.strip().partition(" ")
        found = self._resolve(path)
        if found is None:
            return
        node_path, idx = found
        tokens = _TOKEN.findall(rest)
        values = {idx: tokens[0]} if idx is not None and tokens else (
            {} if idx is not None else dict(enumerate(tokens[: len(self.nodes[node_path].fields)])))
        self._assign(node_path, values)

    def _assign(self, path: str, values: dict[int, str], mirror: bool = True) -> None:
        node = self.nodes[path]
        if node.readonly:
            return
        changed: dict[int, str] = {}
        for i, token in values.items():
            new = node.fields[i].normalise(token)
            if new is None:
                continue
            old, node.tokens[i] = node.tokens[i], new
            changed[i] = new
            if path in _LINKS and new == "ON" and old != "ON":
                self._link_on(path, i)
            if node.fields[i].name == "sel" and new != "OFF":
                self._steal_insert(path, new)
        if mirror and (m := _STRIP.match(path)):
            self._mirror(path, m, changed)

    def _steal_insert(self, owner: str, sel: str) -> None:
        for path, node in self.nodes.items():
            if path != owner and path.endswith("/insert") and node.tokens[2] == sel:
                node.tokens[2] = "OFF"

    def _partner(self, path: str) -> str | None:
        m = _STRIP.match(path)
        if not m:
            return None
        index = int(m[2])
        link = self.nodes[nodes.LINK_NODE[m[1]]]
        if link.tokens[(index - 1) // 2] != "ON":
            return None
        return f"/{m[1]}/{((index - 1) ^ 1) + 1:02d}{m[3] or ''}"

    def _mirror(self, path: str, m: re.Match[str], changed: dict[int, str]) -> None:
        top = (m[3] or "").lstrip("/").split("/")[0]
        partner = self._partner(path)
        if partner is None or partner not in self.nodes or top not in (*_LINK_COPIED, "config"):
            return
        fields = self.nodes[path].fields
        same = {i: t for i, t in changed.items() if fields[i].name not in _NOT_MIRRORED}
        if same:
            self._assign(partner, same, mirror=False)

    def _link_on(self, link_path: str, pair: int) -> None:
        kind = _LINKS[link_path]
        odd, even = 2 * pair + 1, 2 * pair + 2
        for suffix in nodes.STRIP_NODES[kind]:
            if suffix.split("/")[0] not in _LINK_COPIED:
                continue
            src, dst = (self.nodes[f"/{kind}/{n:02d}/{suffix}"] for n in (odd, even))
            dst.tokens[:] = src.tokens
        self.nodes[f"/{kind}/{even:02d}/config"].tokens[2] = self.nodes[f"/{kind}/{odd:02d}/config"].tokens[2]
        for n, pan in ((odd, "-100"), (even, "+100")):
            for suffix in nodes.STRIP_NODES[kind]:
                node = self.nodes.get(f"/{kind}/{n:02d}/{suffix}")
                if node and suffix.split("/")[0] == "mix":
                    for i, f in enumerate(node.fields):
                        if f.name == "pan":
                            node.tokens[i] = pan

    # ---- datasets --------------------------------------------------------------------------

    def _audio_paths(self) -> list[str]:
        return [p for p in self.nodes if not p.startswith(_META)]

    def _sync_scene_node(self, slot: int) -> None:
        scene = self.scenes.get(slot)
        tokens = [f'"{scene.name}"', f'"{scene.notes}"', scene.safes, "1"] if scene else ['""', '""', "%000000000", "0"]
        self.nodes[f"/-show/showfile/scene/{slot:03d}"].tokens = tokens

    def _dataset(self, address: str, args: list[Any]) -> int:
        kind, slot = args[0], args[1] if len(args) > 1 and isinstance(args[1], int) else -1
        if kind != "scene":
            return 1
        ok = 0 <= slot <= 99
        if address in ("/save", "/rename") and not all(str(a).isascii() for a in args[2:]):
            return 0
        if address == "/save" and len(args) > 3 and len(str(args[3])) > 33:
            return 0
        if address == "/save" and ok:
            name, notes = (str(a) for a in (args[2:4] + ["", ""])[:2])
            name, notes = name[:16], notes[:32]
            self.scenes[slot] = Scene(name, notes, "%000000000", {p: list(self.nodes[p].tokens) for p in self._audio_paths()})
            self.nodes["/-show/prepos/current"].tokens = [str(slot)]
        elif address == "/load" and slot in self.scenes:
            for p, tokens in self.scenes[slot].state.items():
                self.nodes[p].tokens = list(tokens)
            self.nodes["/-show/prepos/current"].tokens = [str(slot)]
        elif address == "/delete" and slot in self.scenes:
            del self.scenes[slot]
        elif address == "/rename" and slot in self.scenes and len(args) > 2:
            self.scenes[slot].name = str(args[2])[:16]
        elif address == "/copy" and slot in self.scenes and len(args) > 2 and 0 <= args[2] <= 99:
            self.scenes[args[2]] = copy.deepcopy(self.scenes[slot])
            slot = args[2]
        else:
            return 0
        self._sync_scene_node(slot)
        return 1

    # ---- network ---------------------------------------------------------------------------

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                data, peer = self._sock.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                return
            self._peer = peer
            self.counters.packets += 1
            if self.silent:
                continue
            if self.drop_every and self.counters.packets % self.drop_every == 0:
                self.counters.dropped += 1
                continue
            try:
                address, args = decode(data)
                with self.lock:
                    self._handle(address, args, peer)
            except (ValueError, IndexError, struct.error):
                continue

    def _reply(self, peer: tuple[str, int], address: str, *args: Any) -> None:
        for noise in self.noise:
            self._sock.sendto(encode(noise[0], *noise[1]), peer)
        self._sock.sendto(encode(address, *args), peer)

    def _handle(self, address: str, args: list[Any], peer: tuple[str, int]) -> None:
        if address == "/" and args:
            self.writes.append(str(args[0]))
            self._write_line(str(args[0]))
            self._reply(peer, "/", args[0])
        elif address == "/node" and args:
            if (text := self._text(str(args[0]))) is not None:
                self._reply(peer, "node", text + "\n")
        elif address == "/xinfo":
            self._reply(peer, "/xinfo", self.host, "sim-x32", "X32", "4.06")
        elif address == "/info":
            self._reply(peer, "/info", "V2.07", "sim-x32", "X32", "4.06")
        elif address == "/meters" and args:
            floats = [0.0, 1.0, 0.5, 0.25]
            self._reply(peer, str(args[0]), struct.pack("<i", len(floats)) + struct.pack(f"<{len(floats)}f", *floats))
        elif address in ("/copy", "/save", "/load", "/delete", "/rename") and args:
            self.commands.append((address, tuple(args)))
            self._reply(peer, address, args[0], self._dataset(address, args))
        elif (found := self._resolve(address)) is not None and (
                found[1] is not None or len(self.nodes[found[0]].fields) == 1):
            self._typed(address, found, args, peer)

    def _typed(self, address: str, found: tuple[str, int | None], args: list[Any], peer: tuple[str, int]) -> None:
        node_path, idx = found
        node = self.nodes[node_path]
        idx = idx or 0  # a node with a single value is addressed directly
        field_ = node.fields[idx]
        if not args:
            if (value := field_.typed(node.tokens[idx])) is not None:
                self._reply(peer, _norm(address), value)
        elif (token := field_.untyped(args[0])) is not None:
            self.writes.append(f"{_norm(address)} {token}")
            self._assign(node_path, {idx: token})


_LINKS = {path: kind for kind, path in nodes.LINK_NODE.items()}


def _norm(path: str) -> str:
    return "/" + "/".join(p for p in path.split("/") if p)

