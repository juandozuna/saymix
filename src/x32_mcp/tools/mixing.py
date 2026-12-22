"""Everyday mixing: faders, fades, mutes, pans, sends, assignments, groups, names and stereo links."""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from ..console import Console, side_effects
from ..osc import X32Error
from ..strips import Strip, parse_strip
from ..values import COLORS, db_token, differences, parse_line, quote
from .overview import (
    INPUTS,
    READ,
    bits_to_list,
    db_to_pos,
    describe,
    fader_path,
    fmt_db,
    level_of,
    list_to_bits,
    on_path,
    strip_names,
    strips_of,
)

Tap = Literal["IN/LC", "<-EQ", "EQ->", "PRE", "POST", "GRP"]
LINK_NODE = {"ch": "chlink", "auxin": "auxlink", "fxrtn": "fxlink", "bus": "buslink", "mtx": "mtxlink"}
FADE_RATE = 30  # steps per second


def send_path(src: Strip, dest: Strip) -> str:
    """Node of the send from src to dest: channels, aux and fx returns send to buses; buses and main to matrices."""
    if src.kind in INPUTS and dest.kind == "bus" or src.kind in ("bus", "main") and dest.kind == "mtx":
        return f"{src.path}/mix/{dest.index:02d}"
    if src.kind in INPUTS:
        raise X32Error(f"{src} sends to buses, not to {dest}.")
    if src.kind in ("bus", "main"):
        raise X32Error(f"{src} sends to matrices, not to {dest}.")
    raise X32Error(f"{src} has no sends.")


def _on(value: bool) -> str:
    return "ON" if value else "OFF"


class LabelItem(BaseModel):
    strip: str
    name: Annotated[str | None, Field(description="Up to 12 characters; double quotes become single quotes.")] = None
    color: Annotated[str | None, Field(description="OFF RD GN YE BL MG CY WH, or with an 'i' suffix (inverted)")] = None
    icon: Annotated[int | None, Field(ge=1, le=74)] = None


def register(mcp: Any, console: Console) -> None:
    def write(lines: list[str], label: str) -> dict[str, Any]:
        return console.write(lines, label)

    @mcp.tool()
    def x32_set_fader(
        strips: Annotated[list[str], Field(description="e.g. ['ch 1', 'bus 3', 'main', 'dca 2']")],
        db: Annotated[float | None, Field(description="Absolute level, -90 (off) to +10 dB")] = None,
        change_db: Annotated[float | None, Field(description="Relative change in dB instead of db")] = None,
    ) -> dict[str, Any]:
        """Set fader levels in dB, absolute (db) or relative (change_db). Jumps are audible: use x32_fade for
        anything that is playing. Linked strips follow their partner."""
        if (db is None) == (change_db is None):
            raise X32Error("Give exactly one of db and change_db.")
        found = strips_of(strips)
        lines = []
        for s in found:
            if db is not None:
                lines.append(f"{fader_path(s)} {db_token(db)}")
            else:
                current = max(level_of(console.tokens(fader_path(s))[0]), -90.0)
                lines.append(f"{fader_path(s)} {db_token(current + (change_db or 0))}")
        return write(lines, f"Fader {', '.join(map(str, found))} " + (f"{db} dB" if db is not None else f"{change_db:+} dB"))

    @mcp.tool()
    def x32_fade(
        targets: Annotated[list[str], Field(description="Strips whose fader (or send) moves, e.g. ['ch 1', 'ch 2']")],
        to_db: Annotated[float, Field(description="Final level, -90 (off) to +10 dB")],
        seconds: Annotated[float, Field(ge=0.1, description="Duration; capped at 60")],
        send_to: Annotated[str | None, Field(description="Fade the send level to this bus/matrix ('bus 3') instead "
                                             "of the fader")] = None,
    ) -> dict[str, Any]:
        """Smooth timed fade of faders or sends to a level, moving the fader position linearly at 30 steps per second
        (about the feel of a hand fade). Blocks for the duration. Mute state is not touched. Undo returns to the level
        before the fade."""
        seconds = min(seconds, 60.0)
        found = strips_of(targets)
        dest = parse_strip(send_to, "bus", "mtx") if send_to else None
        paths = [send_path(s, dest) + "/level" if dest else fader_path(s) for s in found]
        target_token = db_token(to_db)
        before = console.read_many([*paths, *side_effects(paths)])
        start = {p: db_to_pos(level_of(parse_line(before[p])[1][0])) for p in paths}
        end = db_to_pos(-90.0 if target_token == "-oo" else to_db)
        steps = max(1, round(seconds * FADE_RATE))
        label = f"Fade {', '.join(map(str, found))}{f' send to {dest}' if dest else ''} to {target_token} dB in {seconds:g}s"
        began = time.monotonic()
        try:
            for k in range(1, steps + 1):
                if (wait := began + k * seconds / steps - time.monotonic()) > 0:
                    time.sleep(wait)
                with console.link.lock:
                    for p in paths:
                        console.link.send(p, start[p] + (end - start[p]) * k / steps)
            lines = [f"{p} {target_token}" for p in paths]
            with console.link.lock:
                for line in lines:
                    console.link.write_line(line)
                after = console.read_many(before)
        except X32Error as exc:
            entry = console.record(label, before, {}, incomplete=True)
            raise X32Error(f"{exc}. The fade may be partly done; undo {entry} restores the starting levels.") from exc
        change_id = console.record(label, before, after)
        problems = [f"{p}: {d}" for p, line in zip(paths, lines, strict=True) for d in differences(line, after[p])]
        changed = [{"before": before[p], "after": after[p]} for p in before if before[p] != after[p]]
        return {"change_id": change_id, "label": label, "changed": changed, "problems": problems}

    @mcp.tool()
    def x32_mute(
        strips: Annotated[list[str], Field(description="e.g. ['ch 1', 'bus 2', 'main', 'dca 3']")],
        muted: Annotated[bool, Field(description="true mutes, false unmutes")],
    ) -> dict[str, Any]:
        """Mute or unmute strips (the ON switch of the strip; for a DCA it mutes everything assigned to it). The
        fader level is kept. Muting is immediate and can click; fade first if the strip carries a signal."""
        found = strips_of(strips)
        lines = [f"{on_path(s)} {_on(not muted)}" for s in found]
        return write(lines, f"{'Mute' if muted else 'Unmute'} {', '.join(map(str, found))}")

    @mcp.tool()
    def x32_pan(
        strips: list[str],
        pan: Annotated[float, Field(ge=-100, le=100, description="-100 hard left, 0 centre, +100 hard right; steps of 2")],
    ) -> dict[str, Any]:
        """Set the stereo pan of channels, aux/fx returns, buses or the main LR strip (not mono, matrices or DCAs)."""
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus", "main")
        if any(s.kind == "main" and s.index == 2 for s in found):
            raise X32Error("The mono bus has no pan.")
        return write([f"{s.path}/mix/pan {round(pan)}" for s in found], f"Pan {', '.join(map(str, found))} {pan:+g}")

    @mcp.tool()
    def x32_send(
        strips: Annotated[list[str], Field(description="Sources: ch, aux, fx returns (send to buses) or bus, main "
                                           "(send to matrices)")],
        to: Annotated[str, Field(description="Destination, e.g. 'bus 3' or 'mtx 1'")],
        level_db: Annotated[float | None, Field(description="-90 (off) to +10 dB")] = None,
        on: bool | None = None,
        pan: Annotated[float | None, Field(ge=-100, le=100, description="Send pan, -100 left to +100 right; "
                                           "shared by the destination pair")] = None,
        tap: Annotated[Tap | None, Field(description="Where the send is taken: IN/LC, <-EQ, EQ->, PRE, POST, GRP "
                                         "(GRP follows the destination bus' own setting)")] = None,
    ) -> dict[str, Any]:
        """Set the send of strips to a bus or matrix: level, on/off, pan and tap. Pan and tap exist once per pair of
        destinations (bus 1+2, 3+4, ...) and are written to the odd one. Only the given values are changed."""
        dest = parse_strip(to, "bus", "mtx")
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus", "main")
        if tap == "GRP" and dest.kind == "mtx":
            raise X32Error("Sends to matrices cannot be taken from GRP.")
        lines = []
        for s in found:
            base = send_path(s, dest)
            odd = f"{s.path}/mix/{dest.index - 1 + dest.index % 2:02d}"
            if level_db is not None:
                lines.append(f"{base}/level {db_token(level_db)}")
            if on is not None:
                lines.append(f"{base}/on {_on(on)}")
            if pan is not None:
                lines.append(f"{odd}/pan {round(pan)}")
            if tap is not None:
                lines.append(f"{odd}/type {tap}")
        if not lines:
            raise X32Error("Nothing to set: give level_db, on, pan or tap.")
        result = write(lines, f"Send {', '.join(map(str, found))} to {dest}")
        if (pan is not None or tap is not None) and dest.index % 2 == 0:
            result["note"] = f"Pan and tap were written to {dest.kind} {dest.index - 1}, which carries them for the pair."
        return result

    @mcp.tool(annotations=READ)
    def x32_sends_overview(
        bus: Annotated[str, Field(description="A bus ('bus 3') or matrix ('mtx 1')")],
        include_silent: Annotated[bool, Field(description="Also list sends that are at -oo")] = False,
    ) -> dict[str, Any]:
        """Who sends to this bus or matrix and how much: source, level dB, on/off and tap. Shows active sends only
        unless include_silent."""
        dest = parse_strip(bus, "bus", "mtx")
        sources = [Strip(k, i) for k, n in (("ch", 32), ("auxin", 8), ("fxrtn", 8)) for i in range(1, n + 1)] \
            if dest.kind == "bus" else [Strip("bus", i) for i in range(1, 17)] + [Strip("main", 1), Strip("main", 2)]
        lines = console.read_many(send_path(s, dest) for s in sources)
        names = strip_names(console, [*sources, dest])
        rows = []
        for s in sources:
            t = parse_line(lines[send_path(s, dest)])[1]
            level = level_of(t[1])
            if level > -90 or include_silent:
                odd = console.tokens(f"{s.path}/mix/{dest.index - 1 + dest.index % 2:02d}")
                extra = f" tap={odd[3]}" if len(odd) > 3 else ""
                rows.append(f"{describe(s, names)} {'on' if t[0] == 'ON' else 'OFF'} {fmt_db(level)}dB{extra}")
        return {"destination": describe(dest, names), "sends": rows or ["nothing sends here"]}

    @mcp.tool()
    def x32_main_assign(
        strips: list[str],
        lr: Annotated[bool | None, Field(description="Send to the main left/right bus")] = None,
        mono: Annotated[bool | None, Field(description="Send to the mono/centre bus")] = None,
        mono_level_db: Annotated[float | None, Field(description="Level into the mono bus, -90 to +10 dB")] = None,
    ) -> dict[str, Any]:
        """Assign channels, aux/fx returns or buses to the main LR and/or mono bus, and set the mono send level."""
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus")
        lines = []
        for s in found:
            if lr is not None:
                lines.append(f"{s.path}/mix/st {_on(lr)}")
            if mono is not None:
                lines.append(f"{s.path}/mix/mono {_on(mono)}")
            if mono_level_db is not None:
                lines.append(f"{s.path}/mix/mlevel {db_token(mono_level_db)}")
        if not lines:
            raise X32Error("Nothing to set: give lr, mono or mono_level_db.")
        return write(lines, f"Main assignment {', '.join(map(str, found))}")

    @mcp.tool()
    def x32_groups(
        strips: list[str],
        dca: Annotated[list[int] | None, Field(description="DCA numbers 1-8")] = None,
        mute_groups: Annotated[list[int] | None, Field(description="Mute group numbers 1-6")] = None,
        mode: Annotated[Literal["set", "add", "remove"], Field(
            description="set replaces the strip's assignment, add/remove changes only the listed groups")] = "set",
    ) -> dict[str, Any]:
        """Assign channels, aux/fx returns and buses to DCA groups and/or mute groups. Only the kinds you give are
        touched."""
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus")
        for items, high, what in ((dca, 8, "DCA"), (mute_groups, 6, "mute group")):
            if items and not all(1 <= i <= high for i in items):
                raise X32Error(f"{what} numbers go from 1 to {high}.")
        lines = []
        for s in found:
            current = console.tokens(f"{s.path}/grp")
            for leaf, items, width, token in (("dca", dca, 8, current[0]), ("mute", mute_groups, 6, current[1])):
                if items is None:
                    continue
                have = set(bits_to_list(token, width))
                new = set(items) if mode == "set" else have | set(items) if mode == "add" else have - set(items)
                lines.append(f"{s.path}/grp/{leaf} {list_to_bits(sorted(new), width)}")
        if not lines:
            raise X32Error("Nothing to set: give dca and/or mute_groups.")
        return write(lines, f"Groups {mode} {', '.join(map(str, found))}")

    @mcp.tool()
    def x32_mute_group(
        group: Annotated[int, Field(ge=1, le=6)],
        active: Annotated[bool, Field(description="true mutes every strip assigned to the group")],
    ) -> dict[str, Any]:
        """Switch a mute group on or off (mutes or unmutes all strips assigned to it; see x32_groups)."""
        return write([f"/config/mute/{group} {_on(active)}"], f"Mute group {group} {'on' if active else 'off'}")

    @mcp.tool()
    def x32_label(labels: list[LabelItem]) -> dict[str, Any]:
        """Set name, colour and/or icon on one or more strips in one change. Names hold 12 characters."""
        lines, notes = [], []
        for item in labels:
            s = parse_strip(item.strip)
            if item.name is not None:
                lines.append(f"{s.path}/config/name {quote(item.name)}")
                if len(item.name) > 12 or '"' in item.name:
                    notes.append(f"{s}: name was shortened or its quotes replaced")
            if item.color is not None:
                match = next((c for c in COLORS if c.lower() == item.color.lower()), None)
                if match is None:
                    raise X32Error(f"Colour {item.color!r} is not one of {', '.join(COLORS)}.")
                lines.append(f"{s.path}/config/color {match}")
            if item.icon is not None:
                lines.append(f"{s.path}/config/icon {item.icon}")
        if not lines:
            raise X32Error("Nothing to set: give name, color or icon.")
        result = write(lines, f"Label {', '.join(i.strip for i in labels)}")
        return {**result, "notes": notes} if notes else result

    @mcp.tool()
    def x32_link(
        strips: Annotated[list[str], Field(description="Any strip of each pair: 'ch 3' and 'ch 4' are the same pair")],
        linked: Annotated[bool, Field(description="true links the pair as stereo, false separates it")],
    ) -> dict[str, Any]:
        """Link adjacent strips (1+2, 3+4, ...) as a stereo pair, or unlink them. Linking COPIES the odd strip's
        settings (EQ, dynamics, sends, ...) onto the even strip and changes pans, so the even strip's own settings are
        lost; x32_undo restores them. Linked strips mirror later changes."""
        found = strips_of(strips, "ch", "auxin", "fxrtn", "bus", "mtx")
        lines: dict[str, list[str]] = {}
        for s in found:
            path = f"/config/{LINK_NODE[s.kind]}"
            if path not in lines:
                lines[path] = console.tokens(path)
            lines[path][(s.index - 1) // 2] = _on(linked)
        return write([f"{p} {' '.join(t)}" for p, t in lines.items()],
                     f"{'Link' if linked else 'Unlink'} {', '.join(map(str, found))}")
