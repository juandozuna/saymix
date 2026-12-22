"""The console as agents use it: guarded, verified, journalled writes plus snapshots and undo."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import nodes
from .osc import OscLink, X32Error, X32Timeout
from .values import differences, make_line, parse_line, to_number

State = dict[str, str]  # node path -> full node line, both starting with "/"

# Things that no undo can bring back. Allowed only when the owner sets X32_ALLOW_DESTRUCTIVE=1.
_DESTRUCTIVE = re.compile(
    r"^/-action(/(initall|initlib|initshow|formatcard|delsession|delmarker|setip)(/.*)?)?$|^/-prefs/ip(/.*)?$", re.IGNORECASE)
_LINK_NODES = set(nodes.LINK_NODE.values())
_KNOWN = frozenset(nodes.snapshot_nodes())


class Blocked(X32Error):
    pass


def normalise(path: str) -> str:
    return "/" + re.sub(r"/+", "/", path.strip()).strip("/")


def _is_link(path: str) -> bool:
    return path in _LINK_NODES or path.rsplit("/", 1)[0] in _LINK_NODES


def _moved(line: str, actual: str) -> bool:
    """Whether a single numeric value was asked to be something other than what the console shows."""
    wanted, have = to_number(parse_line(line)[1][0]), to_number(parse_line(actual)[1][0])
    return wanted is not None and wanted != have


def side_effects(paths: Iterable[str]) -> list[str]:
    """Nodes the console may change by itself when the given paths are written."""
    watch: dict[str, None] = {}
    for path in paths:
        if m := re.match(r"/(ch|auxin|fxrtn|bus|mtx)/(\d\d)/(.+)", path):
            partner = ((int(m[2]) - 1) ^ 1) + 1  # 1<->2, 3<->4: mirrored when the pair is linked
            node = next((n for n in sorted(nodes.STRIP_NODES[m[1]], key=len, reverse=True)
                         if m[3] == n or m[3].startswith(n + "/")), None)
            if node:
                watch[f"/{m[1]}/{partner:02d}/{node}"] = None
        if re.search(r"/insert(/sel)?$", path):  # an FX insert belongs to one strip: the last one wins
            watch.update(dict.fromkeys(p for p in nodes.snapshot_nodes() if p.endswith("/insert")))
        if path.startswith("/headamp/"):
            watch.update(dict.fromkeys(p for p in nodes.snapshot_nodes() if p.startswith("/headamp/")))
        for kind, link in nodes.LINK_NODE.items():  # linking copies the odd strip onto the even one
            if path == link or path.startswith(link + "/"):
                watch.update(dict.fromkeys(p for i in range(1, nodes.STRIP_COUNT[kind] + 1)
                                           for p in nodes.strip_nodes(kind, i)))
                if kind in ("ch", "auxin"):
                    watch.update(dict.fromkeys(p for p in nodes.snapshot_nodes() if p.startswith("/headamp/")))
    return list(watch)


class Console:
    def __init__(self, link: OscLink, data_dir: Path, allow_destructive: bool = False) -> None:
        self.link, self.data_dir, self.allow_destructive = link, Path(data_dir), allow_destructive
        self._journal = self.data_dir / "journal.jsonl"
        self._last_id = 0
        (self.data_dir / "snapshots").mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> Console:
        host = os.environ.get("X32_HOST", "").strip()
        if not host:
            raise X32Error("X32_HOST is not set. Set it to the console's IP address.")
        data_dir = Path(os.environ.get("X32_DATA_DIR") or Path.home() / ".x32_mcp").expanduser()
        data_dir.mkdir(parents=True, exist_ok=True)
        return cls(OscLink(host, int(os.environ.get("X32_PORT", "10023")), lock_file=data_dir / "desk.lock"), data_dir,
                   os.environ.get("X32_ALLOW_DESTRUCTIVE", "") == "1")

    # ---- reading -------------------------------------------------------------------------------

    def read(self, path: str) -> str:
        """One node or leaf as its text line. Raises if the console does not know it."""
        line = self.link.node(normalise(path))
        if line is None and normalise(path) in _KNOWN:
            raise X32Timeout(f"The console did not answer for {normalise(path)}; the network is losing packets.")
        if line is None:
            raise X32Error(f"The console has no parameter {normalise(path)!r}.")
        return line

    def tokens(self, path: str) -> list[str]:
        return parse_line(self.read(path))[1]

    def read_many(self, paths: Iterable[str]) -> State:
        """Read many nodes, keyed by path. Raises if any of them is missing: a partial state is unsafe."""
        wanted = list(dict.fromkeys(normalise(p) for p in paths))
        with self.link.lock:
            found = self.link.nodes(wanted)
            return {p: found.get(p) or self.read(p) for p in wanted}

    # ---- writing -------------------------------------------------------------------------------

    def guard(self, address: str) -> None:
        """Refuse irreversible commands. Call before any typed send that does not go through write()."""
        if re.search(r"[*?\[\]{}]", address):
            raise X32Error("Wildcards are not allowed in addresses.")
        if _DESTRUCTIVE.match(normalise(address)) and not self.allow_destructive:
            raise Blocked(f"{normalise(address)} cannot be undone, so it is switched off. The owner can enable it by "
                          "setting X32_ALLOW_DESTRUCTIVE=1 in this MCP server's environment. Do not work around this.")

    def write(self, lines: Iterable[str], label: str) -> dict[str, Any]:
        """Write node lines, read them back, journal the change.

        Lines may address a node ('/ch/01/config "Kick" 2 RD 1', trailing values optional) or a single leaf
        ('/ch/01/mix/fader -5.0'). 'changed' also lists side effects on other strips (stereo-link mirroring, an FX
        insert taken from another strip), and undo covers them. Returns {change_id, label, changed: [{before, after}], problems: [...]}.
        The console silently ignores invalid values, so callers must pass 'problems' on to the agent.
        """
        wanted: list[tuple[str, str]] = []
        for line in lines:
            if any(ord(c) < 32 for c in line):
                raise X32Error("Control characters are not allowed in a console line.")
            path, tokens = parse_line(line)
            path = normalise(path)
            if not tokens:
                raise X32Error(f"No value given for {path}.")
            self.guard(path)
            wanted.append((path, make_line(path, tokens)))
        written = list(dict.fromkeys(p for p, _ in wanted))
        with self.link.lock:
            before = self.read_many([*written, *side_effects(written)])
            try:
                for _, line in wanted:
                    self.link.write_line(line)
                after = self.read_many(before)
            except X32Error as exc:
                entry = self.record(label, before, {}, incomplete=True)
                raise type(exc)(f"{exc} The change may be partly applied; undo {entry} restores it.") from exc
            change_id = self.record(label, before, after)
        last = dict(wanted)
        problems = [f"{p}: {d}" for p, line in last.items() for d in differences(line, after[p])]
        problems += [f"{p}: did not move from {parse_line(after[p])[1][0]} (asked {parse_line(line)[1][0]}); the console's "
                     "steps are coarser here" for p, line in last.items()
                     if len(parse_line(line)[1]) == len(parse_line(after[p])[1]) == 1 and before[p] == after[p]
                     and not differences(line, after[p]) and _moved(line, after[p])]
        changed = [{"before": before[p], "after": after[p]} for p in before if before[p] != after[p]]
        return {"change_id": change_id, "label": label, "changed": changed, "problems": problems}

    def command(self, address: str, *args: Any, label: str, before: State | None = None,
                expect_status: bool = False) -> dict[str, Any]:
        """Run a typed OSC command (/-action, /save, /load, ...) and journal it.

        Pass 'before' (for example take_state()) when the command changes parameters that undo must restore.
        With expect_status, the reply is (what, 1|0) and 0 raises.
        """
        self.guard(address)
        reply: list[Any] = []
        with self.link.lock:
            if expect_status:
                try:
                    reply = self.link.query(address, *args, retries=1, timeout=5.0)
                except X32Timeout as exc:
                    entry = self.record(label, before or {}, {}, undoable=before is not None, incomplete=True)
                    raise X32Timeout(f"{exc} It is unknown whether '{label}' happened; it is logged as {entry}.") from exc
                if not reply or reply[-1] != 1:
                    raise X32Error(f"The console refused: {address} {args}")
            else:
                self.link.send(address, *args)
            change_id = self.record(label, before or {}, {}, undoable=before is not None)
        return {"change_id": change_id, "label": label, "reply": reply, "undoable": before is not None}

    def set_status(self, values: dict[str, int], label: str) -> dict[str, Any]:
        """Set /-stat values (talkback, oscillator, solo, screen) and confirm them. Journalled, not undoable."""
        for address in values:
            self.guard(address)
        with self.link.lock:
            pending = dict(values)
            for _ in range(3):
                for address, value in pending.items():
                    self.link.send(address, value)
                time.sleep(0.05)
                pending = {a: v for a, v in pending.items() if self._status(a) != v}
                if not pending:
                    break
            change_id = self.record(label, {}, {}, undoable=False)
        problems = [f"{a}: sent {v}, but the console did not confirm it. Check it on the desk." for a, v in pending.items()]
        return {"change_id": change_id, "label": label, "problems": problems}

    def _status(self, address: str) -> Any:
        try:
            return (self.link.query(address, retries=2) or [None])[0]
        except X32Timeout:
            return None

    # ---- whole-state changes -------------------------------------------------------------------

    def take_state(self, paths: Iterable[str] | None = None) -> State:
        return self.read_many(paths if paths is not None else nodes.snapshot_nodes())

    def apply_state(self, target: State, mute_first: Iterable[str] = ()) -> list[str]:
        """Make the console match target, writing only what differs. Returns remaining differences.

        mute_first: strip paths ('/ch/05') muted before anything else is touched. Their 'mix' line, written last,
        sets the final mute state, so strips whose 'mix' node is not in target are never muted. Order matters on a real desk:
          * switching a stereo link ON copies odd onto even, and writes to a linked strip mirror to its partner, so
            links that must change are dropped first, final links are set next, and strips are then rewritten until
            they read back correctly;
          * an FX insert belongs to one strip, so changing inserts are released before they are assigned.
        """
        for path in target:
            self.guard(path)
        with self.link.lock:
            current = self.read_many(target)
            changing = [p for p in target if current[p] != target[p]]
            if not changing:
                return []
            target = {**self._keep(target, changing), **target}
            strips = [normalise(s) for s in mute_first if f"{normalise(s)}/mix" in target]
            for strip in strips:
                self.link.write_line(f"{strip}/mix/on OFF")
            for path in changing:
                if _is_link(path):
                    self.link.write_line(target[path])
                elif path.endswith("/insert"):
                    self.link.write_line(f"{path}/sel OFF")
            muted = {f"{s}/mix" for s in strips}
            for _ in range(4):
                time.sleep(0.05)
                now = self.read_many(target)
                left = [p for p in target if now[p] != target[p]]
                if not left:
                    return []
                for path in sorted(left, key=lambda p: (p.endswith("/mix"), p in muted)):
                    self.link.write_line(target[path])
            now = self.read_many(target)
        return [f"{p}: {d}" for p in target for d in differences(target[p], now[p], exact=True)]

    def _keep(self, target: State, changing: list[str]) -> State:
        """Present values that changing links or inserts would disturb and that target says nothing about."""
        triggers = [p for p in changing if _is_link(p) or re.search(r"/insert(/sel)?$", p)]
        leaf_parents = {p.rsplit("/", 1)[0] for p in target if p not in _KNOWN}
        return self.read_many(p for p in side_effects(triggers) if p not in target and p not in leaf_parents)

    def change_state(self, target: State, label: str, mute_first: Iterable[str] = ()) -> dict[str, Any]:
        """apply_state with a journal entry, rolled back automatically if the desk does not end up matching."""
        with self.link.lock:
            before = self.read_many(target)
            change_id = self.record(label, before, target)
            try:
                left = self.apply_state(target, mute_first)
                failure = f"did not verify: {left[:5]}" if left else None
            except (X32Error, OSError) as exc:
                failure = f"failed: {exc}"
            if failure:
                try:
                    stuck = self.apply_state(before, mute_first)
                except (X32Error, OSError) as exc:
                    stuck = [str(exc)]
                if stuck:
                    raise X32Error(f"{label} {failure} ROLLBACK INCOMPLETE, some strips may be muted: {stuck[:5]} When the "
                                   f"console answers again, undo {change_id} restores everything.")
                self.record(f"Rolled back: {label}", {}, {}, undoable=False, undoes=change_id)
                raise X32Error(f"{label} {failure} The previous state was restored.")
        changed = sum(before[p] != target[p] for p in target)
        return {"change_id": change_id, "label": label, "nodes_changed": changed, "verified": True}

    # ---- snapshots -----------------------------------------------------------------------------

    def save_snapshot(self, name: str, state: State | None = None) -> str:
        state = state or self.take_state()
        slug = re.sub(r"[^\w-]+", "-", name).strip("-")[:40] or "snapshot"
        file = self.data_dir / "snapshots" / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}.json"
        file.write_text(json.dumps(state, indent=0, ensure_ascii=True))
        return file.stem

    def list_snapshots(self) -> list[str]:
        return sorted((f.stem for f in (self.data_dir / "snapshots").glob("*.json")), reverse=True)

    def load_snapshot(self, snapshot_id: str) -> State:
        if snapshot_id not in self.list_snapshots():
            raise X32Error(f"No snapshot {snapshot_id!r}.")
        return json.loads((self.data_dir / "snapshots" / f"{snapshot_id}.json").read_text())

    # ---- journal -------------------------------------------------------------------------------

    def record(self, label: str, before: State, after: State, undoable: bool = True, **extra: Any) -> str:
        self._last_id = max(self._last_id + 1, time.time_ns() // 1000)
        change_id = f"c{self._last_id}"
        kept = {p: line for p, line in before.items() if after.get(p) != line}
        entry = {"id": change_id, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label, "undoable": undoable,
                 "before": kept, "after": {p: after[p] for p in kept if p in after}, **extra}
        with self.link.lock, self._journal.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return change_id

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        """Newest first. Entries already undone carry undone=True."""
        if not self._journal.exists():
            return []
        entries = []
        for line in self._journal.read_text().splitlines():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:  # a line cut short by a crash must not take undo down with it
                entries.append({"id": "damaged", "time": "", "label": "(damaged log line)", "undoable": False,
                                "before": {}, "after": {}})
        undone = {e["undoes"] for e in entries if "undoes" in e}
        for e in entries:
            e["undone"] = e["id"] in undone
        return entries[::-1][:limit]

    def undo(self, change_id: str | None = None) -> dict[str, Any]:
        """Restore the values from before a change (default: the newest one not yet undone)."""
        with self.link.lock:
            return self._undo(change_id)

    def _undo(self, change_id: str | None) -> dict[str, Any]:
        entries = self.history(10_000)
        if change_id is None:
            entry = next((e for e in entries if not e["undone"] and "undoes" not in e and e["before"]), None)
        else:
            entry = next((e for e in entries if e["id"] == change_id), None)
        if entry is None:
            raise X32Error("Nothing to undo." if change_id is None else f"No change {change_id!r}.")
        if not entry["undoable"] or not entry["before"]:
            raise X32Error(f"{entry['label']!r} changed nothing that can be undone.")
        now = self.read_many(entry["before"])
        touched = [p for p, line in entry["after"].items() if now.get(p) != line]
        # Strips that get another source or identity are muted while they are rewritten.
        strips = sorted({m[1] for p in entry["before"] if (m := re.fullmatch(r"(/(?:ch|auxin|bus|mtx)/\d\d)/config", p))})
        left = self.apply_state(entry["before"], strips)
        new_id = self.record(f"Undo: {entry['label']}", now, entry["before"], undoes=entry["id"])
        return {"change_id": new_id, "undid": entry["id"], "label": entry["label"], "problems": left,
                "overwrote_later_changes": touched}


Register = Callable[[Any, Console], None]
