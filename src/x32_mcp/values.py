"""Parsing and comparing X32 node text lines such as '/ch/01/config "Kick" 2 RD 1'."""

from __future__ import annotations

import math
import re
import unicodedata

from .osc import X32Error

COLORS = ("OFF", "RD", "GN", "YE", "BL", "MG", "CY", "WH", "OFFi", "RDi", "GNi", "YEi", "BLi", "MGi", "CYi", "WHi")

_TOKEN = re.compile(r'"[^"]*"|\S+')
_K = re.compile(r"^([+-]?\d+)k(\d*)$")


def parse_line(line: str) -> tuple[str, list[str]]:
    """Split a node line into (path, tokens). Quoted strings keep their quotes."""
    path, _, rest = line.strip().partition(" ")
    return "/" + path.strip("/"), _TOKEN.findall(rest)


def make_line(path: str, tokens: list[str]) -> str:
    return " ".join(["/" + path.strip("/"), *tokens])


def quote(text: str, limit: int = 12) -> str:
    """Quote a string for a node line. The console cannot escape double quotes, so they become single."""
    clean = re.sub(r"[\x00-\x1f]", " ", text).replace('"', "'")
    return f'"{clean[:limit]}"'


def fit_text(text: str, limit: int) -> str:
    """Text the console accepts for stored names: plain ASCII (it refuses accents), no double quotes, cut to limit."""
    plain = unicodedata.normalize("NFKD", text.replace('"', "'")).encode("ascii", "ignore").decode()
    plain = re.sub(r"[\x00-\x20\x7f]+", " ", plain).strip()
    cut = plain[:limit]
    if len(plain) > limit and plain[limit] != " ":  # do not leave a stub of one to three letters
        cut = re.sub(r" \S{1,3}$", "", cut)
    return cut.rstrip()


def unquote(token: str) -> str:
    return token[1:-1] if len(token) >= 2 and token[0] == token[-1] == '"' else token


def to_number(token: str) -> float | None:
    """Numeric value of a token: '-oo' -> -inf, '1k97' -> 1970, '+3.0' -> 3. None when not numeric."""
    if token == "-oo":
        return float("-inf")
    if match := _K.match(token):
        return float(f"{match[1]}.{match[2] or 0}") * 1000
    try:
        return float(token)
    except ValueError:
        return None


def db_token(db: float) -> str:
    """Level in dB as a node token; anything at or below -90 dB is off."""
    if math.isnan(db) or db > 10:
        raise X32Error(f"Level {db} dB is out of range: the maximum is +10 dB.")
    return "-oo" if db <= -90 else f"{db:.1f}"


def same_token(wanted: str, actual: str) -> bool:
    """True when the console kept the value asked for, allowing for its own rounding steps."""
    if wanted == actual:
        return True
    a, b = to_number(wanted), to_number(actual)
    if a is None or b is None:
        return False
    if a == b:
        return True
    if float("-inf") in (a, b):
        return max(a, b) <= -87
    return abs(a - b) <= max(1.0, 0.04 * abs(a))


def differences(wanted: str, actual: str | None, exact: bool = False) -> list[str]:
    """Human-readable differences between a line that was written and the line read back."""
    if actual is None:
        return ["the console does not know this parameter"]
    want, got = parse_line(wanted)[1], parse_line(actual)[1]
    out = []
    for i, token in enumerate(want):
        have = got[i] if i < len(got) else "(nothing)"
        if token != have and (exact or not same_token(token, have)):
            out.append(f"value {i + 1}: asked {token}, console has {have}")
    return out
