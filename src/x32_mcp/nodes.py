"""The X32 node tree: every readable group of parameters, and the strip layout used by reordering."""

from __future__ import annotations


def _r(first: int, last: int, width: int = 2) -> list[str]:
    return [f"{i:0{width}d}" for i in range(first, last + 1)]


_DYN = ["dyn", "dyn/filter", "insert"]
_SENDS16 = [f"mix/{n}" for n in _r(1, 16)]
_SENDS6 = [f"mix/{n}" for n in _r(1, 6)]
_EQ4 = ["eq", *(f"eq/{n}" for n in range(1, 5))]
_EQ6 = ["eq", *(f"eq/{n}" for n in range(1, 7))]

# Nodes of one strip, in the order they are written. "mix" (on, fader, pan) goes last on purpose:
# a strip that is being rewritten stays muted until everything else is in place.
STRIP_NODES: dict[str, list[str]] = {
    "ch": ["config", "delay", "preamp", "gate", "gate/filter", *_DYN, *_EQ4, *_SENDS16, "grp", "automix", "mix"],
    "auxin": ["config", "preamp", *_EQ4, *_SENDS16, "grp", "mix"],
    "fxrtn": ["config", *_EQ4, *_SENDS16, "grp", "mix"],
    "bus": ["config", *_DYN, *_EQ6, *_SENDS6, "grp", "mix"],
    "mtx": ["config", "preamp", *_DYN, *_EQ6, "mix"],
    "main": ["config", *_DYN, *_EQ6, *_SENDS6, "mix"],
    "dca": ["config", ""],
}
STRIP_COUNT = {"ch": 32, "auxin": 8, "fxrtn": 8, "bus": 16, "mtx": 6, "dca": 8}
LINK_NODE = {"ch": "/config/chlink", "auxin": "/config/auxlink", "fxrtn": "/config/fxlink",
             "bus": "/config/buslink", "mtx": "/config/mtxlink"}

CONFIG_NODES = [
    *(f"/config/{n}" for n in (
        "chlink", "auxlink", "fxlink", "buslink", "mtxlink", "mute", "linkcfg", "mono", "solo", "talk",
        "talk/A", "talk/B", "osc", "userrout/out", "userrout/in", "routing", "routing/IN", "routing/AES50A",
        "routing/AES50B", "routing/CARD", "routing/OUT", "routing/PLAY")),
    *(f"/config/userctrl/{s}{x}" for s in "ABC" for x in ("", "/enc", "/btn")),
    *(f"/config/{n}" for n in ("tape", "amixenable", "dp48", "dp48/assign", "dp48/link", "dp48/grpname")),
]


def strip_path(kind: str, index: int) -> str:
    """'ch', 1 -> '/ch/01'. DCAs are not zero padded. For 'main', index 1 is st (LR) and 2 is m (mono)."""
    if kind == "main":
        return "/main/" + ("st", "m")[index - 1]
    if not 1 <= index <= STRIP_COUNT[kind]:
        raise ValueError(f"{kind} {index} does not exist (1-{STRIP_COUNT[kind]})")
    return f"/dca/{index}" if kind == "dca" else f"/{kind}/{index:02d}"


def strip_nodes(kind: str, index: int) -> list[str]:
    base = strip_path(kind, index)
    return [f"{base}/{n}" if n else base for n in STRIP_NODES[kind]]


def fx_nodes() -> list[str]:
    # Slots 5-8 are insert-only and have no source node.
    return [p for i in range(1, 9) for p in ([f"/fx/{i}"] + ([f"/fx/{i}/source"] if i <= 4 else []) + [f"/fx/{i}/par"])]


def output_nodes() -> list[str]:
    out = [p for n in _r(1, 16) for p in (f"/outputs/main/{n}", f"/outputs/main/{n}/delay")]
    out += [f"/outputs/aux/{n}" for n in _r(1, 6)]
    out += [p for n in _r(1, 16) for p in (f"/outputs/p16/{n}", f"/outputs/p16/{n}/iQ")]
    return out + [f"/outputs/{k}/{n}" for k in ("aes", "rec") for n in _r(1, 2)]


SAFES_NODE = "/-show/showfile/show"


def snapshot_nodes() -> list[str]:
    """Every node that makes up the audio state of the desk (what a scene stores, plus the show safes)."""
    strips = [p for kind in ("ch", "auxin", "fxrtn", "bus", "mtx") for i in range(1, STRIP_COUNT[kind] + 1)
              for p in strip_nodes(kind, i)]
    strips += [p for i in (1, 2) for p in strip_nodes("main", i)]
    strips += [p for i in range(1, 9) for p in strip_nodes("dca", i)]
    return [*CONFIG_NODES, *strips, *fx_nodes(), *output_nodes(),
            *(f"/headamp/{n}" for n in _r(0, 127, 3)), SAFES_NODE]
