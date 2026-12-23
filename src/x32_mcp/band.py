"""Band memory: in-ear recipes per kind of player, what a channel is (from its name), the level maths and the
musicians file. Pure logic and storage; nothing here talks to the console (see tools/band.py).

All levels are dB. "Main level" is what a channel has in the main mix (its fader plus the DCAs it belongs to).
Every in-ear level is an offset from that, so a mix can be brought back on another desk layout.
"""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .osc import X32Error
from .strips import Strip

INSTRUMENTS = ("voice", "speech", "guitar", "bass", "keys", "kick", "snare", "toms", "overheads", "percussion",
               "tracks", "click")
DRUMS = ("kick", "snare", "toms", "overheads")
PLAYERS = ("guitarist", "singer", "drummer", "bassist", "keys", "speaker")
PLAYER_INSTRUMENT = {"guitarist": "guitar", "singer": "voice", "bassist": "bass", "keys": "keys", "speaker": "speech"}

FLOOR_DB = -90.0
NO_MIX_DB = -10.0  # level given to every channel when there is no main mix yet
MIX_THRESHOLD_DB = -40.0  # a channel below this is not part of the main mix
SILENT_DB = -60.0  # a send at or below this is as good as off, and must not weigh on averages
MONO_PAIR_DB = -3.0  # a stereo pair into a mono bus: each side loses 3 dB
MAX_SEND_DB = 10.0
STEP_DB = 0.5


# ---- recipes ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OwnRel:
    """A level given relative to the player's own channels ("click own-8"), never louder than them."""

    delta: float


# dB relative to the channel's level in the main mix. None = off. "own" is the player's own channels.
# The guitarist column was used on a real desk by the owner. The others are UNTESTED starting points.
RECIPES: dict[str, dict[str, float | OwnRel | None]] = {
    "guitarist": {"own": 5, "guitar": -5, "keys": -3, "voice": -4, "bass": -4, "kick": -8, "snare": -8, "toms": -10,
                  "overheads": -5, "percussion": -10, "tracks": -6, "speech": -10, "click": OwnRel(-8)},
    "singer": {"own": 6, "guitar": -6, "keys": -2, "voice": -4, "bass": -8, "kick": -9, "snare": -9, "toms": -12,
               "overheads": -12, "percussion": -12, "tracks": -6, "speech": -10, "click": OwnRel(-12)},
    "drummer": {"own": 3, "kick": 3, "snare": 3, "toms": 3, "overheads": 3, "guitar": -8, "keys": -6, "voice": -5,
                "bass": 0, "percussion": -6, "tracks": -4, "speech": -10, "click": OwnRel(0)},
    "bassist": {"own": 5, "bass": -6, "guitar": -6, "keys": -4, "voice": -5, "kick": -2, "snare": -2, "toms": -8,
                "overheads": -8, "percussion": -8, "tracks": -5, "speech": -10, "click": OwnRel(-8)},
    "keys": {"own": 5, "keys": -6, "guitar": -6, "voice": -4, "bass": -4, "kick": -8, "snare": -8, "toms": -10,
             "overheads": -10, "percussion": -10, "tracks": -5, "speech": -10, "click": OwnRel(-8)},
    "speaker": {"own": 3, "tracks": -10, "keys": -10, "click": None},  # everything else off
}


@dataclass
class Choice:
    """What one source gets: dB from the main level (or from the own level when rel_own), None = off."""

    value: float | None
    origin: str
    rel_own: bool = False
    missing: bool = False  # the recipe has no entry for this instrument (left off)


def recipe_choice(player: str, instrument: str, own: bool) -> Choice:
    recipe = RECIPES[player]
    if own:
        return Choice(recipe["own"], "recipe (own)")  # type: ignore[arg-type]
    if instrument not in recipe:
        return Choice(None, "recipe (nothing for this instrument: off)", missing=player != "speaker")
    value = recipe[instrument]
    if isinstance(value, OwnRel):
        return Choice(value.delta, f"recipe (click {abs(value.delta):g} dB below own)" if value.delta
                      else "recipe (click as loud as own)", rel_own=True)
    return Choice(value, "recipe")


# ---- what a channel is -----------------------------------------------------------------------------------------

_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")


def tokens_of(text: str) -> list[str]:
    """Lower-case words and numbers of a name, without accents: 'KickIn2' -> ['kick', 'in', '2']."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.findall(r"[a-z]+|\d+", _SPLIT.sub(" ", plain).lower())


def norm(text: str) -> str:
    """Name as compared for matching: accents, case and spacing do not matter."""
    return " ".join(tokens_of(text))


# Whole tokens only (a regex must match the entire word, so 'OH' never matches 'Ohio'). Short names are listed exactly.
_WORDS: dict[str, str] = {
    "kick": r"kick\w*|kik|kck|bd|bombo|bassdrum\w*|bdrum",
    "snare": r"snare\w*|snr|sn|caja|cajas|redoblante\w*|tarola",
    "toms": r"toms?|tomtoms?|floor",
    "overheads": r"oh[lr]?|ohs|ovh\w*|overhead\w*|hihat\w*|hh|hats?|cymbals?|cym|platillos?|crash|ride",
    "percussion": r"perc\w*|congas?|bongos?|timbal\w*|cajon\w*|shakers?|tambourine|pandero|pandereta|pads?|spd|djembe"
                  r"|cowbell|claps?|guiro|maracas?|claves|drums?|drm|drumkit|bateria",
    "tracks": r"pistas?|tracks?|trks?|loops?|playbacks?|sequences?|seq|secuencias?|stems?",
    "click": r"click\w*|clic|clk|metronom\w*|claqueta|metro",
    "voice": r"vox|voz|voces|voice\w*|vocal\w*|voc|vocs|vcl|lv|lvox|bgv\w*|coros?|choir|singers?|cantantes?",
    "speech": r"speakers?|speech|pastor\w*|hosts?|mc|predicador\w*|preacher|locutor\w*|presenter|orador\w*|lectern"
              r"|podium|pulpito|anfitrion\w*|moderador\w*",
    "guitar": r"guitar\w*|guit|gtr\w*|egtr|agtr|gtar",
    "bass": r"bass|basses|bassist\w*|bassgtr|bassguitar|bajo|bajos|bajista|bx|ebass|dbass|upright|contrabajo",
    "keys": r"keys?|keyz|keyb\w*|kbd|kb|pianos?|pno|teclas?|teclad\w*|synths?|synth\w*|sinte\w*|sintetizador\w*|organ"
            r"|organo|rhodes|wurli\w*|nord",
}
_WEAK = {"guitar": r"ac|acoustic\w*|acustic\w*"}  # only used when nothing else was found
_EXCLUDED = {
    "talkback": (r"talkback|talk\w*|tb|tbk|intercom|comms?", "talkback: never changed"),
    "stream": (r"stream\w*|transmi\w*|broadcast\w*|livestream|zoom|online|webcast",
               "transmission or stream return: left alone"),
    "crowd": (r"crowd\w*|audience|public\w*|publico|ambien\w*|amb|ambi|aud|room|rooms|applause|aplausos",
              "crowd or ambience: left alone"),
}
# Phrases are replaced before single words are looked at ('bass drum' must not become a bass).
_PHRASES = (
    (r"\bbass drums?\b", "kick"),
    (r"\bdrums? (?:pads?|parallel|paralelo|machine)\b", "percussion"),
    (r"\bclick (?:track|trk)s?\b|\b(?:track|trk) click\b", "click"),
)


def recognise(name: str, ignore_words: tuple[str, ...] = ()) -> tuple[str | None, str | None]:
    """(instrument, None) for a name that tells what the channel is, (None, reason) for talkback, crowd or a stream
    return, (None, None) when it cannot be placed. ignore_words: words not to read, such as the musician's own name."""
    words = [w for w in tokens_of(name) if w not in ignore_words]
    text = " ".join(words)
    for word in words:
        for pattern, reason in _EXCLUDED.values():
            if re.fullmatch(pattern, word):
                return None, reason
    for pattern, instrument in _PHRASES:
        text = re.sub(pattern, f" _{instrument} ", text)
    found: list[str] = []
    for word in text.split():
        if word.startswith("_"):
            found.append(word[1:])
            continue
        match = next((i for i, pattern in _WORDS.items() if re.fullmatch(pattern, word)), None)
        if match:
            found.append(match)
    if not found:
        weak = next((i for i, p in _WEAK.items() if any(re.fullmatch(p, w) for w in text.split())), None)
        return weak, None
    if "bass" in found:  # 'bass guitar', 'synth bass' are basses; 'bajo bombo' is a kick
        return next((i for i in found if i in (*DRUMS, "percussion")), "bass"), None
    return found[0], None


# ---- levels ----------------------------------------------------------------------------------------------------


def main_level(fader: float, dca_faders: list[float]) -> float:
    """Level in the main mix: the fader plus the faders of its DCAs, floor -90."""
    if fader <= FLOOR_DB:
        return FLOOR_DB
    return max(FLOOR_DB, fader + sum(max(FLOOR_DB, d) for d in dca_faders))


@dataclass
class Source:
    """One channel, or a stereo pair of linked channels, taking part in the in-ear mix."""

    strips: list[Strip]
    names: list[str]
    instrument: str | None = None
    own: bool = False
    actual: list[float] = field(default_factory=list)  # main level of each strip
    muted: bool = False
    excluded: str | None = None
    ignored: bool = False

    @property
    def level(self) -> float:
        return max(self.actual)

    @property
    def label(self) -> str:
        return f"{self.strips[0]}" + (f"+{self.strips[1].index}" if len(self.strips) > 1 else "")

    @property
    def name(self) -> str:
        return self.names[0] or str(self.strips[0])


@dataclass
class Basis:
    mode: str  # "main mix" or "fixed"
    above: int
    total: int
    median: float | None
    base: list[float]


def basis_of(levels: list[float]) -> Basis:
    """The level each source is taken to have in the main mix. With fewer than half of the sources above -40 dB
    there is no main mix yet and every source is taken at -10 dB. Otherwise one that is below -40 uses the median
    of those above (this only matters for the player's own channels: others that are down are left alone)."""
    above = [x for x in levels if x > MIX_THRESHOLD_DB]
    if not levels or len(above) * 2 < len(levels):
        return Basis("fixed", len(above), len(levels), None, [NO_MIX_DB] * len(levels))
    median = statistics.median(above)
    return Basis("main mix", len(above), len(levels), median, [x if x > MIX_THRESHOLD_DB else median for x in levels])


def step(db: float) -> float:
    return math.floor(db / STEP_DB + 0.5) * STEP_DB


# ---- memory ----------------------------------------------------------------------------------------------------


def recall(entry: dict[str, Any] | None, source: Source) -> Choice | None:
    """What the musician had before for this source: the same channel name and instrument, else the average of that
    instrument (own channels with own channels, others with others). None when nothing fits."""
    if not entry or not source.instrument:
        return None
    mine = [norm(n) for n in source.names if n]
    saved = entry["sources"]
    exact = next((s for s in saved if s["instrument"] == source.instrument and norm(s["name"]) in mine), None)
    if exact:
        group, how = [exact], f"memory (same channel '{exact['name']}')"
    else:
        group = [s for s in saved if s["instrument"] == source.instrument and bool(s["own"]) == source.own]
        if not group:
            return None
        how = "memory (same instrument)" if len(group) == 1 else f"memory (average of {len(group)} {source.instrument})"
    if source.instrument == "click" and all(s.get("rel_own") is not None for s in group):
        values = [s["rel_own"] for s in group]
        return Choice(sum(values) / len(values), how + ", relative to own", rel_own=True)
    values = [s["offset"] for s in group if s["offset"] is not None]
    return Choice(sum(values) / len(values) if values else None, how)


def choose(player: str, source: Source, entry: dict[str, Any] | None) -> Choice:
    assert source.instrument
    return recall(entry, source) or recipe_choice(player, source.instrument, source.own)


def heard_targets(sources: list[Source], base: list[float], choices: list[Choice], mono_bus: bool
                  ) -> tuple[list[float | None], list[str]]:
    """The level each source should be heard at, in dB. Click is placed last: relative to the own channels and
    never louder than them. Returns (targets, notes)."""
    notes: list[str] = []
    out: list[float | None] = [None] * len(sources)
    for i, (src, choice) in enumerate(zip(sources, choices, strict=True)):
        if choice.rel_own or choice.value is None:
            continue
        out[i] = base[i] + choice.value + (MONO_PAIR_DB if mono_bus and len(src.strips) > 1 else 0.0)
    own = [t for t, s in zip(out, sources, strict=True) if s.own and t is not None]
    for i, (src, choice) in enumerate(zip(sources, choices, strict=True)):
        if not choice.rel_own or choice.value is None:
            continue
        if not own:
            notes.append(f"{src.label} click left off: none of the player's own channels is heard.")
            continue
        out[i] = min(max(own) + choice.value, max(own))
    return out, notes


# ---- sends -----------------------------------------------------------------------------------------------------


@dataclass
class Unit:
    """One channel strip sending to one bus."""

    source: int
    strip: Strip
    bus: Strip
    target: float | None  # heard level wanted; None = off
    actual: float  # channel fader plus DCAs
    tap: str
    can_switch: bool  # the tap of this pair may be set to PRE without disturbing another bus
    # results
    level: float | None = None  # new send level; None = off
    new_tap: str | None = None
    follows_main: bool = False
    capped: bool = False
    unreachable: bool = False  # POST and the channel fader is down: it cannot be heard
    tap_note: str | None = None


def solve_sends(units: list[Unit]) -> float:
    """Fill in the send level of every unit. Returns the dB the whole mix was lowered to keep the loudest send at 0."""
    raw: dict[int, float] = {}
    for n, u in enumerate(units):
        if u.target is None:
            continue
        post = u.tap == "POST"
        if u.tap in ("POST", "GRP") and u.can_switch:
            u.new_tap, post = "PRE", False
        elif u.tap == "GRP":
            u.tap_note = "tap follows the bus setting; treated as pre-fader"
        if post:
            u.follows_main = True
            if u.actual <= FLOOR_DB:
                u.unreachable = True
                continue
            raw[n] = u.target - u.actual
        else:
            raw[n] = u.target
    for n, value in raw.items():
        units[n].capped = value > MAX_SEND_DB
    normal = [v for n, v in raw.items() if not units[n].capped]
    shift = max(0.0, max(normal, default=0.0))
    for n, value in raw.items():
        level = step(min(value - shift, MAX_SEND_DB))
        units[n].level = None if level <= FLOOR_DB else level
    return shift


# ---- remembering -----------------------------------------------------------------------------------------------


def heard_level(level: float, on: bool, tap: str, actual: float) -> float | None:
    """What a send is heard at, in dB: None when off, or when it follows a channel that is down (unknown)."""
    if not on or level <= SILENT_DB:
        return -math.inf
    if tap == "POST":
        return None if actual <= FLOOR_DB else level + actual
    return level


def memory_entries(sources: list[Source], base: list[float], heard: list[float | None], mono_bus: bool
                   ) -> list[dict[str, Any]]:
    """What to keep for each source: offset = heard level minus main level (None = off). A stereo pair into a mono bus
    is stored 3 dB higher, so that it transfers to any bus. The click also keeps its level below the own channels."""
    out: list[dict[str, Any]] = []
    absolute: list[float | None] = []  # the level heard, on the same scale for every source
    for src, b, h in zip(sources, base, heard, strict=True):
        if h is None:
            continue
        adjust = -MONO_PAIR_DB if mono_bus and len(src.strips) > 1 else 0.0
        offset = None if math.isinf(h) else round(h + adjust - b, 2)
        out.append({"name": src.name, "instrument": src.instrument, "own": src.own, "offset": offset})
        absolute.append(None if offset is None else offset + b)
    own = [a for e, a in zip(out, absolute, strict=True) if e["own"] and a is not None]
    for e, a in zip(out, absolute, strict=True):
        if e["instrument"] == "click" and a is not None and own:
            e["rel_own"] = round(a - max(own), 2)
    return out


def describe_differences(player: str, entries: list[dict[str, Any]]) -> list[str]:
    """Plain words for what differs from the recipe, per instrument (own channels apart)."""
    groups: dict[tuple[str, bool], list[float | None]] = {}
    wanted: dict[tuple[str, bool], Choice] = {}
    for e in entries:
        choice = recipe_choice(player, e["instrument"], e["own"])
        mine = e.get("rel_own") if choice.rel_own else e["offset"]
        if choice.rel_own and mine is None and e["offset"] is not None:
            continue  # a click with no own channel to compare with
        key = (e["instrument"], e["own"])
        groups.setdefault(key, []).append(mine)
        wanted[key] = choice
    # "Everything 3 dB lower" is one remark, not one for each instrument
    gaps = [v - wanted[k].value for k, vs in groups.items() for v in vs  # type: ignore[operator]
            if v is not None and wanted[k].value is not None and not wanted[k].rel_own]
    overall = step(statistics.median(gaps)) if len(gaps) > 2 else 0.0
    overall = overall if abs(overall) >= 1 else 0.0
    out = [f"the whole mix {abs(overall):g} dB {'louder' if overall > 0 else 'quieter'} than the recipe; besides that:"
           ] if overall else []
    for (instrument, own), values in groups.items():
        label = ("own " if own else "") + instrument
        want = wanted[(instrument, own)].value
        mine = [v for v in values if v is not None]
        if not mine:
            if want is not None:
                out.append(f"{label} is off; the recipe has it at {want:+g} dB")
            continue
        avg = sum(mine) / len(mine) - (0 if wanted[(instrument, own)].rel_own else overall)
        if want is None:
            out.append(f"{label} is on at {avg:+.1f} dB; the recipe has it off")
        elif abs(avg - want) >= 1:
            rel = " (relative to the own channels)" if wanted[(instrument, own)].rel_own else ""
            out.append(f"{label} {abs(step(avg - want)):g} dB {'louder' if avg > want else 'quieter'} than the "
                       f"recipe{rel}")
    return out or ["the same as the recipe (within 1 dB)"]


# ---- the musicians file ----------------------------------------------------------------------------------------


class MusiciansFile:
    """<data_dir>/musicians.json. A missing file is an empty memory; a damaged one is an error and is never overwritten."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "musicians.json"

    def _damaged(self, why: str) -> X32Error:
        return X32Error(f"{self.path} is damaged ({why}). It was not changed. Fix or move it, or build from the recipe "
                        "with fresh=true.")

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise self._damaged(str(exc)) from exc
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise self._damaged(str(exc)) from exc
        musicians = data.get("musicians") if isinstance(data, dict) else None
        if not isinstance(musicians, dict):
            raise self._damaged("no 'musicians' list")
        for key, entry in musicians.items():
            ok = isinstance(entry, dict) and isinstance(entry.get("sources"), list) and entry.get("player") in PLAYERS \
                and all(isinstance(s, dict) and {"name", "instrument", "own", "offset"} <= set(s) for s in entry["sources"])
            if not ok:
                raise self._damaged(f"entry {key!r} is not in the expected shape")
        return musicians

    def _save(self, musicians: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".musicians-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "musicians": musicians}, f, indent=1, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, name: str) -> dict[str, Any] | None:
        return self.load().get(norm(name))

    def put(self, name: str, player: str, sources: list[dict[str, Any]], channels: int) -> dict[str, Any]:
        musicians = self.load()
        entry = {"name": name.strip(), "player": player, "date": date.today().isoformat(), "channels": channels,
                 "sources": sources}
        musicians[norm(name)] = entry
        self._save(musicians)
        return entry

    def forget(self, name: str) -> dict[str, Any]:
        musicians = self.load()
        key = norm(name)
        if key not in musicians:
            known = ", ".join(e["name"] for e in musicians.values()) or "nobody"
            raise X32Error(f"{name!r} is not remembered. Remembered: {known}.")
        entry = musicians.pop(key)
        self._save(musicians)
        return entry
