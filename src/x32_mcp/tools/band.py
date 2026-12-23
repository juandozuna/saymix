"""Band memory: build an in-ear (monitor bus) mix for a musician from a recipe, and remember what each musician ended
up with so it can be brought back at another show, even if channels, their order or the buses changed."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import Field

from .. import band
from ..band import (
    DRUMS,
    FLOOR_DB,
    INSTRUMENTS,
    PLAYER_INSTRUMENT,
    RECIPES,
    Basis,
    MusiciansFile,
    Source,
    Unit,
)
from ..console import Console
from ..osc import X32Error
from ..strips import Strip, parse_strip
from ..values import db_token, parse_line, unquote
from .overview import bits_to_list, level_of

CONSIDERED = [Strip("ch", i) for i in range(1, 33)] + [Strip("auxin", i) for i in range(1, 9)]
LINK_NODE = {"ch": "chlink", "auxin": "auxlink", "bus": "buslink"}
Player = Literal["guitarist", "singer", "drummer", "bassist", "keys", "speaker"]
TOLERANCE_DB = 0.15  # the console shows 0.1 dB steps


# ---- reading the desk ------------------------------------------------------------------------------------------


def _tokens(state: dict[str, str], path: str) -> list[str]:
    return parse_line(state[path])[1]


def _db(token: str) -> float:
    return max(level_of(token), FLOOR_DB)


def _linked(state: dict[str, str], strip: Strip) -> bool:
    return _tokens(state, f"/config/{LINK_NODE[strip.kind]}")[(strip.index - 1) // 2] == "ON"


def _name(state: dict[str, str], strip: Strip) -> str:
    return unquote(_tokens(state, f"{strip.path}/config")[0]).strip()


def read_desk(console: Console) -> dict[str, str]:
    """Everything needed to tell what each channel is and how loud it is in the main mix."""
    paths = [f"/config/{n}" for n in LINK_NODE.values()]
    for s in CONSIDERED:
        paths += [f"{s.path}/config", f"{s.path}/mix", f"{s.path}/grp"]
    paths += [f"/dca/{i}" for i in range(1, 9)]
    for b in range(1, 17):
        paths += [f"/bus/{b:02d}/config", f"/bus/{b:02d}/mix"]
    return console.read_many(paths)


def _level_of_strip(state: dict[str, str], strip: Strip) -> tuple[float, bool]:
    """(main level, muted) of a channel: its fader plus the DCAs it belongs to."""
    mix, grp = _tokens(state, f"{strip.path}/mix"), _tokens(state, f"{strip.path}/grp")
    dcas = bits_to_list(grp[0], 8)
    dca_faders = [_db(_tokens(state, f"/dca/{d}")[1]) for d in dcas]
    muted = mix[0] != "ON" or any(_tokens(state, f"/dca/{d}")[0] != "ON" for d in dcas)
    return band.main_level(_db(mix[1]), dca_faders), muted


def group_sources(state: dict[str, str]) -> list[Source]:
    """Channels and aux inputs of the desk; a linked stereo pair is one source."""
    out = []
    for s in CONSIDERED:
        linked = _linked(state, s)
        if s.index % 2 == 0 and linked:
            continue
        strips = [s, Strip(s.kind, s.index + 1)] if linked else [s]
        measured = [_level_of_strip(state, x) for x in strips]
        out.append(Source(strips, [_name(state, x) for x in strips], actual=[m[0] for m in measured],
                          muted=any(m[1] for m in measured)))
    return out


def _parse_instruments(instruments: dict[str, str] | None) -> dict[str, str]:
    out = {}
    for key, value in (instruments or {}).items():
        strip = parse_strip(key, "ch", "auxin")
        word = value.strip().lower()
        if word not in (*INSTRUMENTS, "ignore"):
            raise X32Error(f"{value!r} for {key} is not an instrument. Use one of: {', '.join(INSTRUMENTS)}, or "
                           "'ignore' to leave the channel alone.")
        out[strip.path] = word
    return out


def classify(sources: list[Source], overrides: dict[str, str], words: tuple[str, ...],
             band_names: dict[tuple[str, ...], str]) -> None:
    """Say what each source is: what the agent stated, else what its name says, else the instrument of a remembered
    musician whose name it carries (band_names)."""
    for src in sources:
        forced = next((overrides[s.path] for s in src.strips if s.path in overrides), None)
        if forced == "ignore":
            src.ignored = True
        elif forced:
            src.instrument = forced
        else:
            for name in src.names:
                instrument, reason = band.recognise(name, words)
                if reason:
                    src.excluded, src.instrument = reason, None
                    break
                src.instrument = src.instrument or instrument
            if not src.instrument and not src.excluded:
                src.instrument = next((i for w, i in band_names.items() if _named(src, w)), None)


def pick_own(sources: list[Source], player: str, musician: str, words: tuple[str, ...],
             own: list[str] | None) -> None:
    """Mark the player's own channels: as stated; for a drummer all drum channels (and any with their name); else
    those with the musician's name; else the only channel (or pair) of the player's instrument."""
    usable = [s for s in sources if not s.ignored and not s.excluded]
    if own:
        chosen = []
        for text in own:
            strip = parse_strip(text, "ch", "auxin")
            src = next(s for s in sources if strip in s.strips)
            if src.ignored or src.excluded:
                raise X32Error(f"{strip} cannot be {musician}'s own channel: it is {src.excluded or 'marked ignore'}. "
                               "Change it with instruments={'" + str(strip) + "': '<instrument>'} if that is wrong.")
            chosen.append(src)
    elif player == "drummer" and (drums := [s for s in usable if s.instrument in DRUMS or _named(s, words)]):
        chosen = drums  # every drum channel is the drummer's own, plus anything with their name
    elif by_name := [s for s in usable if _named(s, words)]:
        chosen = by_name
    else:
        wanted = PLAYER_INSTRUMENT.get(player)
        matching = [s for s in usable if wanted and s.instrument == wanted]
        if len(matching) == 1:
            chosen = matching
        else:
            options = ", ".join(f"{s.label} ({s.name})" for s in (matching or usable) if s.instrument) or "none"
            raise X32Error(f"Which channels are {musician}'s own? No channel has {musician}'s name, and "
                           f"{len(matching)} channels are {wanted or 'drums'}. Give own=['ch 5', ...]. "
                           f"Recognised channels: {options}.")
    for src in chosen:
        src.own = True
        src.instrument = src.instrument or PLAYER_INSTRUMENT.get(player, "percussion")


def _named(src: Source, words: tuple[str, ...]) -> bool:
    return bool(words) and any(_contains(band.tokens_of(n), words) for n in src.names)


def _contains(tokens: list[str], words: tuple[str, ...]) -> bool:
    n = len(words)
    return any(tuple(tokens[i:i + n]) == words for i in range(len(tokens) - n + 1))


def find_buses(state: dict[str, str], bus: str | None, musician: str) -> list[Strip]:
    """The musician's bus, or both buses of the pair. Given as 'bus 3' (a linked partner is added), else found by name:
    'Ana', or 'Ana L' with 'Ana R'."""
    if bus:
        strip = parse_strip(bus, "bus")
        partner = Strip("bus", strip.index - 1 + 2 * (strip.index % 2))
        return sorted([strip, partner] if _linked(state, strip) else [strip], key=lambda b: b.index)
    words = band.tokens_of(musician)
    names = {i: band.tokens_of(_name(state, Strip("bus", i))) for i in range(1, 17)}
    exact = [i for i, t in names.items() if t == words]
    left = [i for i, t in names.items() if t == [*words, "l"]]
    right = [i for i, t in names.items() if t == [*words, "r"]]
    found: list[int] | None = None
    if len(left) == len(right) == 1 and not exact:
        found = sorted([left[0], right[0]])
    elif exact and not left and not right:
        found = sorted({k for i in exact for k in ([i, i - 1 + 2 * (i % 2)] if _linked(state, Strip("bus", i)) else [i])})
        if len(found) > 2 or (len(exact) > 1 and len(found) != 2):
            found = None
    if found is None:
        custom = [f"bus {i} '{_name(state, Strip('bus', i))}'" for i in range(1, 17)
                  if not re.fullmatch(r"bus \d+", band.norm(_name(state, Strip("bus", i))))]
        raise X32Error(f"Which bus is {musician}'s? None or several are named like that. Bus names: "
                       f"{', '.join(custom) or 'all buses still have their default names'}. Give bus='bus 3'.")
    return [Strip("bus", i) for i in found]


def read_sends(console: Console, sources: list[Source], buses: list[Strip]) -> dict[str, str]:
    """The sends of every channel to the buses and to their pair partners (pan and tap live on the odd bus)."""
    odds = sorted({b.index - 1 + b.index % 2 for b in buses})
    return console.read_many(f"{st.path}/mix/{n:02d}" for src in sources for st in src.strips
                             for odd in odds for n in (odd, odd + 1))


@dataclass
class Setup:
    state: dict[str, str]
    sources: list[Source]  # recognised, to be treated
    others: list[Source]  # not placed, talkback, crowd, streams, ignored
    buses: list[Strip]
    basis: Basis
    sends: dict[str, str]

    @property
    def mono(self) -> bool:
        return len(self.buses) == 1


def set_up(console: Console, musician: str, player: str, bus: str | None, own: list[str] | None,
           instruments: dict[str, str] | None, remembered: dict[str, dict[str, Any]]) -> Setup:
    state = read_desk(console)
    words = tuple(band.tokens_of(musician))
    sources = group_sources(state)
    band_names = {tuple(band.tokens_of(e["name"])): PLAYER_INSTRUMENT[e["player"]] for e in remembered.values()
                  if e["player"] in PLAYER_INSTRUMENT}
    classify(sources, _parse_instruments(instruments), words, band_names)
    pick_own(sources, player, musician, words, own)
    buses = find_buses(state, bus, musician)
    for s in sources:
        if s.instrument and not s.own and all(_tokens(state, f"{x.path}/config")[3] == "0" for x in s.strips):
            s.excluded = "no input is assigned to it"
    used = [s for s in sources if s.instrument and not s.ignored and not s.excluded]
    basis = band.basis_of([s.level for s in used])
    if basis.median is not None:  # a mic that is parked must not suddenly open in someone's ears
        for s in used:  # the click is never in the main mix, so its fader says nothing
            if not s.own and s.instrument != "click" and s.level <= band.MIX_THRESHOLD_DB:
                s.excluded = "its fader is down in the main mix, so it seems not to be in use"
        basis.base = [b for s, b in zip(used, basis.base, strict=True) if not s.excluded]
        used = [s for s in used if not s.excluded]
    others = [s for s in sources if s not in used]
    return Setup(state, used, others, buses, basis,
                 read_sends(console, sources, buses))


def _send(setup: Setup, strip: Strip, bus: Strip) -> tuple[bool, float]:
    on, level, *_ = _tokens(setup.sends, f"{strip.path}/mix/{bus.index:02d}")
    return on == "ON", _db(level)


def _tap(setup: Setup, strip: Strip, bus: Strip) -> str:
    return _tokens(setup.sends, f"{strip.path}/mix/{bus.index - 1 + bus.index % 2:02d}")[3]


def _bus_label(state: dict[str, str], bus: Strip) -> str:
    name = _name(state, bus)
    return f"{bus} ({name})" if name else str(bus)


def _show(on: bool, level: float) -> str:
    if level <= FLOOR_DB:
        return "off"
    return f"{level:+.1f} dB" + ("" if on else " (send switched off)")


# ---- building the mix ------------------------------------------------------------------------------------------


def _units(setup: Setup, targets: list[float | None]) -> list[Unit]:
    wanted = {b.index for b in setup.buses}
    units = []
    for i, (src, target) in enumerate(zip(setup.sources, targets, strict=True)):
        for strip, actual in zip(src.strips, src.actual, strict=True):
            for bus in setup.buses:
                odd = bus.index - 1 + bus.index % 2
                others = {odd, odd + 1} - wanted
                free = not any(_audible(setup, strip, Strip("bus", o)) for o in others)
                units.append(Unit(i, strip, bus, target, actual, _tap(setup, strip, bus), free))
    return units


def _audible(setup: Setup, strip: Strip, bus: Strip) -> bool:
    on, level = _send(setup, strip, bus)
    return on and level > FLOOR_DB


def _effective_post(u: Unit) -> bool:
    return (u.new_tap or u.tap) == "POST"


def build(console: Console, musician: str, player: str, setup: Setup, entry: dict[str, Any] | None,
          dry_run: bool) -> dict[str, Any]:
    state, buses = setup.state, setup.buses
    choices = [band.choose(player, s, entry) for s in setup.sources]
    targets, notes = band.heard_targets(setup.sources, setup.basis.base, choices, setup.mono)
    units = _units(setup, targets)
    shift = band.solve_sends(units)

    lowers: list[str] = []
    taps: list[str] = []
    raises: list[str] = []
    seen_taps: set[str] = set()
    rows, warnings = [], list(notes)
    for i, (src, choice) in enumerate(zip(setup.sources, choices, strict=True)):
        mine = [u for u in units if u.source == i]
        shown = []
        for u in mine:
            on, level = _send(setup, u.strip, u.bus)
            path = f"{u.strip.path}/mix/{u.bus.index:02d}"
            if u.unreachable:
                after = "unchanged (the channel fader is down)"
            else:
                after = "off" if u.level is None else f"{u.level:+.1f} dB"
                before_heard = band.heard_level(level, on, u.tap, u.actual)
                after_heard = -math.inf if u.level is None else u.level + (u.actual if _effective_post(u) else 0.0)
                lower = after_heard < (-math.inf if before_heard is None else before_heard) - 0.01
                changes, raising = [], []
                if u.level is None:
                    if on and level > FLOOR_DB:
                        changes.append(f"{path}/level -oo")
                else:
                    if level <= FLOOR_DB or abs(level - u.level) > TOLERANCE_DB:
                        changes.append(f"{path}/level {db_token(u.level)}")
                    if not on:
                        raising.append(f"{path}/on ON")
                tap_path = f"{u.strip.path}/mix/{u.bus.index - 1 + u.bus.index % 2:02d}/type"
                if u.new_tap and u.new_tap != u.tap and tap_path not in seen_taps:
                    seen_taps.add(tap_path)
                    taps.append(f"{tap_path} {u.new_tap}")
                (lowers if lower else raises).extend(changes)
                raises.extend(raising)
                if u.level is not None and on and level > FLOOR_DB and u.level - level > 6:
                    warnings.append(f"{src.label} ({src.name}): its send goes up {u.level - level:.1f} dB.")
            shown.append((u, _show(on, level), after))
        first = shown[0]
        row: dict[str, Any] = {"channel": src.label, "name": src.name, "instrument": src.instrument, "own": src.own,
                               "before": first[1], "after": first[2], "from": choice.origin}
        if first[0].new_tap:
            row["tap"] = f"{first[0].new_tap} (was {first[0].tap})"
        elif first[0].tap != "POST" or first[0].follows_main:
            row["tap"] = first[0].tap
        if any((a, b) != (first[1], first[2]) for _, a, b in shown):
            row["detail"] = [f"{u.strip} to {u.bus}: {a} -> {b}" for u, a, b in shown]
        rows.append(row)
    muted = [f"{s.label} ({s.name})" for i, s in enumerate(setup.sources)
             if s.muted and any(u.level is not None for u in units if u.source == i)]
    if muted:
        warnings.append(f"Muted on the desk (own mute or DCA), so not heard until unmuted: {', '.join(muted)}.")
    follows = sorted({f"{setup.sources[u.source].label} ({setup.sources[u.source].name})" for u in units
                      if u.follows_main and not u.unreachable and u.level is not None})
    if follows:
        warnings.append("Follows the main fader (its send is post-fader and the neighbour bus of the pair is in use, so "
                        f"the tap was left alone): {', '.join(follows)}.")
    for u in units:
        s = setup.sources[u.source]
        if u.unreachable:
            warnings.append(f"{s.label} ({s.name}): its fader is down, so a post-fader send cannot be heard; left as it was.")
        if u.capped:
            warnings.append(f"{s.label} ({s.name}): its send is capped at +10 dB and is still too quiet, because the "
                            "channel fader is low and the send follows it.")
        if u.tap_note:
            warnings.append(f"{s.label} ({s.name}): {u.tap_note}.")
    for src, choice in zip(setup.sources, choices, strict=True):
        if choice.missing:
            warnings.append(f"The {player} recipe has no level for another {src.instrument}: {src.label} ({src.name}) "
                            "was left off.")
    if RECIPES[player].get("click") is not None and not any(s.instrument == "click" for s in setup.sources):
        warnings.append("No click channel was recognised, so none was added. Name it (click, metronomo) or say which "
                        "channel with instruments={'ch 16': 'click'}.")
    for bus in buses:
        on, fader = _tokens(state, f"{bus.path}/mix")[0] == "ON", _db(_tokens(state, f"{bus.path}/mix")[1])
        if not on:
            warnings.append(f"{_bus_label(state, bus)} is muted.")
        if fader < band.MIX_THRESHOLD_DB:
            warnings.append(f"The fader of {_bus_label(state, bus)} is down at {fader:+.1f} dB.")
    if setup.mono and any(len(s.strips) > 1 for s in setup.sources):
        warnings.append("Stereo pairs go into one mono bus: each side was lowered 3 dB.")
    if shift:
        warnings.append(f"The whole mix was lowered {shift:.1f} dB so that the loudest send stays at 0 dB.")

    memory = any(c.origin.startswith("memory") for c in choices)
    result: dict[str, Any] = {
        "musician": musician, "player": player, "source": "memory" if memory else "recipe",
        "buses": [_bus_label(state, b) for b in buses], "basis": _basis_text(setup.basis),
        "ceiling_shift_db": round(shift, 1), "rows": rows, "warnings": list(dict.fromkeys(warnings)),
        "untouched": untouched(setup, with_sends=True), "dry_run": dry_run, "write": None,
    }
    lines = [*lowers, *taps, *raises]
    if not lines:
        result["write"] = {"changed": False, "message": "The sends already match; nothing was written."}
    elif dry_run:
        result["write"] = {"changed": False, "message": f"Dry run: {len(lines)} values would be written."}
    else:
        done = console.write(lines, f"In-ears for {musician} on {', '.join(str(b) for b in buses)}")
        result["write"] = {"changed": True, "change_id": done["change_id"], "problems": done["problems"],
                           "nodes_changed": len(done["changed"])}
    return result


def _basis_text(basis: Basis) -> dict[str, Any]:
    text: dict[str, Any] = {"mode": "main mix" if basis.mode == "main mix" else "fixed -10 dB (no main mix yet)",
                            "recognised_channels": basis.total, "above_-40_dB": basis.above}
    if basis.median is not None:
        text["median_above_-40_dB"] = round(basis.median, 1)
    return text


def untouched(setup: Setup, with_sends: bool = False) -> list[dict[str, str]]:
    """Channels left alone, with the reason. Channels that still have their default name are listed together, unless
    one of them is sending to the bus."""
    out, unnamed = [], []
    for src in setup.others:
        sending = ""
        if with_sends:
            for bus in setup.buses:
                for strip in src.strips:
                    if _audible(setup, strip, bus):
                        sending = f"; it is sending {_send(setup, strip, bus)[1]:+.1f} dB to {bus} and was left that way"
        default = all(not n or re.fullmatch(r"(ch|aux|auxin) \d+", band.norm(n)) for n in src.names)
        if default and not src.ignored and not sending:
            unnamed.append(src.label)
            continue
        reason = "marked ignore" if src.ignored else src.excluded or (
            "name not recognised; say what it is with instruments={'" + str(src.strips[0]) + "': '<instrument>'} "
            "or 'ignore'")
        out.append({"channel": src.label, "name": src.name, "reason": reason + sending})
    if unnamed:
        out.append({"channel": ", ".join(unnamed), "name": "", "reason": "still have their default name; left alone"})
    return out


# ---- remembering -----------------------------------------------------------------------------------------------


def remember(console: Console, store: MusiciansFile, musician: str, player: str, setup: Setup) -> dict[str, Any]:
    heard: list[float | None] = []
    skipped = []
    for src in setup.sources:
        levels = [band.heard_level(_send(setup, st, b)[1], _send(setup, st, b)[0], _tap(setup, st, b), act)
                  for st, act in zip(src.strips, src.actual, strict=True) for b in setup.buses]
        known = [x for x in levels if x is not None]
        heard.append(max(known) if known else None)
        if not known:
            skipped.append(f"{src.label} ({src.name}): its send follows a channel fader that is down; not stored.")
    entries = band.memory_entries(setup.sources, setup.basis.base, heard, setup.mono)
    if not any(e["offset"] is not None for e in entries):
        raise X32Error(f"{', '.join(_bus_label(setup.state, b) for b in setup.buses)} has no audible send from any "
                       "recognised channel, so there is nothing to remember. Build the mix first.")
    channels = sum(len(s.strips) for s, h in zip(setup.sources, heard, strict=True) if h is not None)
    saved = store.put(musician, player, entries, channels)
    return {"saved": {"musician": saved["name"], "player": player, "date": saved["date"], "channels": channels,
                      "file": str(store.path)},
            "basis": _basis_text(setup.basis),
            "differences_from_recipe": band.describe_differences(player, entries),
            "remembered": [{"channel": s.label, "name": s.name, "instrument": s.instrument, "own": s.own,
                            "offset_db": e["offset"]}
                           for s, e in zip([s for s, h in zip(setup.sources, heard, strict=True) if h is not None],
                                           entries, strict=True)],
            "skipped": skipped, "untouched": untouched(setup)}


# ---- tools -----------------------------------------------------------------------------------------------------

Musician = Annotated[str, Field(description="The musician's name as used on the desk, e.g. 'Ana'. Accents and case "
                                "do not matter.")]
BusArg = Annotated[str | None, Field(description="The musician's in-ear bus, e.g. 'bus 3'; its linked stereo partner is "
                                     "included automatically. Omit to find it by bus name ('Ana', or 'Ana L' + 'Ana R').")]
OwnArg = Annotated[list[str] | None, Field(description="The player's own channels, e.g. ['ch 5', 'ch 6']. Omit to find "
                                           "them by the musician's name in channel names, or all drums for a drummer, "
                                           "or the only channel of their instrument.")]
InstrumentsArg = Annotated[dict[str, str] | None, Field(
    description="State or correct what channels are, e.g. {'ch 12': 'speech', 'ch 9': 'ignore'}. Instruments: "
                "voice, speech, guitar, bass, keys, kick, snare, toms, overheads, percussion, tracks, click; "
                "'ignore' leaves a channel alone.")]


def register(mcp: Any, console: Console) -> None:
    @mcp.tool()
    def x32_in_ears(
        musician: Musician,
        player: Annotated[Player | None, Field(description="What the musician plays; sets the recipe. May be omitted "
                                               "for a musician that is remembered.")] = None,
        bus: BusArg = None,
        own: OwnArg = None,
        instruments: InstrumentsArg = None,
        fresh: Annotated[bool, Field(description="True ignores what is remembered and uses the recipe.")] = False,
        dry_run: Annotated[bool, Field(description="True only shows what would change; nothing is written.")] = False,
    ) -> dict[str, Any]:
        """Build the in-ear (monitor bus) mix of one musician from a recipe for their kind of player, or from what
        was remembered for them (x32_remember_musician). Levels are relative to each channel's level in the main
        mix; sends on the musician's bus and, where it is safe, their tap (PRE) are written in one undoable change.
        Channels are recognised from their names (English and Spanish); names that cannot be placed, talkback, crowd
        and stream returns are left untouched and listed. Use dry_run first and read warnings (muted channels,
        channels that follow the main fader, big raises, missing click, muted bus). The recipes other than the
        guitarist's are untested starting points."""
        with console.link.lock:
            store = MusiciansFile(console.data_dir)
            remembered = {} if fresh else store.load()
            entry = remembered.get(band.norm(musician))
            kind = player or (entry["player"] if entry else None)
            if kind is None:
                raise X32Error(f"Which kind of player is {musician}? Nothing is remembered for them; give player= one "
                               f"of {', '.join(RECIPES)}.")
            if fresh and player is None:
                raise X32Error("fresh=true needs player= (guitarist, singer, drummer, bassist, keys or speaker).")
            setup = set_up(console, musician, kind, bus, own, instruments, remembered)
            return build(console, musician, kind, setup, entry, dry_run)

    @mcp.tool()
    def x32_remember_musician(
        musician: Musician,
        player: Annotated[Player, Field(description="What the musician plays.")],
        bus: BusArg = None,
        own: OwnArg = None,
        instruments: InstrumentsArg = None,
    ) -> dict[str, Any]:
        """Save what a musician's in-ear bus sounds like now, so x32_in_ears can bring it back at another show, on
        other channels or another bus. Stores, for each recognised channel, its name, instrument, whether it is
        theirs, and how far its level in the ears is from its level in the main mix. Returns what differs from the
        recipe in plain words. Replaces what was remembered for that name."""
        with console.link.lock:
            store = MusiciansFile(console.data_dir)
            setup = set_up(console, musician, player, bus, own, instruments, store.load())
            return remember(console, store, musician, player, setup)

    @mcp.tool()
    def x32_musicians(
        forget: Annotated[str | None, Field(description="Name of a remembered musician to remove.")] = None,
    ) -> dict[str, Any]:
        """List the musicians whose in-ear mix is remembered (name, player, date saved, channels), or remove one with
        forget. Remembering is done by x32_remember_musician."""
        store = MusiciansFile(console.data_dir)
        gone = store.forget(forget)["name"] if forget else None
        listing = [{"name": e["name"], "player": e["player"], "saved": e.get("date"), "channels": e.get("channels")}
                   for e in store.load().values()]
        return {"musicians": listing, **({"forgotten": gone} if gone else {})}
