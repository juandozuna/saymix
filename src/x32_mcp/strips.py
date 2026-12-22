"""Turning what agents say ("ch 5", "bus3", "main") into console strips, and the console's own index scheme."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .nodes import STRIP_COUNT, strip_path
from .osc import X32Error

_ALIASES = {"ch": "ch", "channel": "ch", "input": "ch", "aux": "auxin", "auxin": "auxin", "fx": "fxrtn", "fxrtn": "fxrtn",
            "fxreturn": "fxrtn", "bus": "bus", "mixbus": "bus", "mtx": "mtx", "matrix": "mtx", "dca": "dca"}
_MAIN = {"main": 1, "mainst": 1, "mainlr": 1, "lr": 1, "st": 1, "master": 1, "mono": 2, "mainm": 2, "mainmono": 2, "mc": 2}

# First index of each kind in the console's flat numbering (assignable controls, -stat/selidx, /load libchan):
# ch 0-31, auxin 32-39, fxrtn 40-47, bus 48-63, mtx 64-69, main LR 70, mono 71, dca 72-79.
FLAT_BASE = {"ch": 0, "auxin": 32, "fxrtn": 40, "bus": 48, "mtx": 64, "main": 70, "dca": 72}


@dataclass(frozen=True)
class Strip:
    kind: str  # ch, auxin, fxrtn, bus, mtx, main, dca
    index: int  # 1-based; for main: 1 = LR, 2 = mono

    @property
    def path(self) -> str:
        return strip_path(self.kind, self.index)

    @property
    def flat(self) -> int:
        return FLAT_BASE[self.kind] + self.index - 1

    def __str__(self) -> str:
        return ("main", "mono")[self.index - 1] if self.kind == "main" else f"{self.kind} {self.index}"


def parse_strip(text: str, *allowed: str) -> Strip:
    """'ch 5', 'Channel05', '/ch/05', 'main' -> Strip. 'allowed' limits the kinds a tool accepts."""
    compact = re.sub(r"[\s/_-]+", "", text.lower())
    strip = None
    if compact in _MAIN:
        strip = Strip("main", _MAIN[compact])
    elif (m := re.fullmatch(r"([a-z]+)(\d+)", compact)) and m[1] in _ALIASES:
        kind, index = _ALIASES[m[1]], int(m[2])
        if not 1 <= index <= STRIP_COUNT[kind]:
            raise X32Error(f"{text!r} does not exist: {kind} goes from 1 to {STRIP_COUNT[kind]}.")
        strip = Strip(kind, index)
    if strip is None:
        raise X32Error(f"Cannot read strip {text!r}. Use e.g. 'ch 5', 'aux 1', 'fx 2', 'bus 3', 'mtx 1', 'main', "
                       "'mono' or 'dca 4'.")
    if allowed and strip.kind not in allowed:
        raise X32Error(f"This tool does not work on {strip}; it accepts: {', '.join(allowed)}.")
    return strip
