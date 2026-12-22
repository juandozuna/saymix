"""Reordering strips so the mix sounds the same: pure logic over node lines, no I/O.

An order is a list: order[new_position - 1] = old index (both 1-based), a full permutation of the kind. The strip that
was at order[n-1] moves to position n, and every reference to it elsewhere on the desk is rewritten to match.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

from . import nodes
from .osc import X32Error
from .strips import FLAT_BASE, Strip
from .values import parse_line, unquote

State = dict[str, str]

KINDS = ("ch", "auxin", "bus", "mtx", "dca")
_NOUN = {"ch": "channel", "auxin": "aux input", "bus": "bus", "mtx": "matrix", "dca": "DCA"}
_OUT_FIRST = {"ch": 26, "auxin": 58, "bus": 4, "mtx": 20}  # /outputs/*/NN src value of strip 1
_OUT_SRC = re.compile(r"^/outputs/(main|aux|p16|aes|rec)/\d\d$")
_USERCTRL = [f"/config/userctrl/{s}/{t}" for s in "ABC" for t in ("enc", "btn")]
_GATE_KEYSRC, _DYN_KEYSRC = 7, 12  # token positions; mtx and main dynamics have no key source
_SAFES = {"auxin": [(7, 0)], "bus": [(8, 0), (2, 0)], "mtx": [(9, 0)], "dca": [(9, 8)]}  # (token, first bit)
_HINT = (" Or use around_pairs=true to keep linked pairs where they are and shift only unlinked strips, or "
         "x32_swap_strips to exchange two strips.")
_SEG = re.compile(r'(\s+)("[^"]*"|\S+)')


def _require(kind: str) -> None:
    if kind == "fxrtn":
        raise X32Error("FX returns cannot be reordered: each one is hard-wired to its effect slot (FX 1 always "
                       "returns slot 1), so a new order would mean different effects.")
    if kind not in KINDS:
        raise X32Error(f"Cannot reorder {kind!r}; the kinds that can be reordered are: {', '.join(KINDS)}.")


class _Line:
    """A node line whose tokens can be replaced or moved while keeping the console's own spacing."""

    def __init__(self, line: str) -> None:
        head = re.match(r"\S+", line)
        self.path, rest = head[0], line[head.end():]
        self.segs = [[ws, tok] for ws, tok in _SEG.findall(rest)]
        self.tail = rest[sum(len(ws) + len(tok) for ws, tok in self.segs):]

    def __len__(self) -> int:
        return len(self.segs)

    def tok(self, i: int) -> str:
        return self.segs[i][1]

    def __str__(self) -> str:
        return self.path + "".join(ws + tok for ws, tok in self.segs) + self.tail


def _reroot(line: str, old: str, new: str) -> str:
    if line.startswith(old):
        return new + line[len(old):]
    moved = _Line(line)
    moved.path = new
    return str(moved)


def _tokens(state: State, path: str) -> list[str]:
    return parse_line(state[path])[1]


def label(state: State, kind: str, index: int) -> str:
    try:
        text = unquote(_tokens(state, Strip(kind, index).path + "/config")[0]).strip()
    except (KeyError, IndexError):
        text = ""
    return f"{Strip(kind, index)} '{text}'" if text else str(Strip(kind, index))


def _partner(state: State, kind: str, index: int) -> int | None:
    if kind not in nodes.LINK_NODE or nodes.LINK_NODE[kind] not in state:
        return None
    flags = _tokens(state, nodes.LINK_NODE[kind])
    if flags[(index - 1) // 2] != "ON":
        return None
    return index + 1 if index % 2 else index - 1


def inverse(order: list[int]) -> list[int]:
    """The order that undoes `order`: remap(remap(s, p), inverse(p)) == s."""
    out = [0] * len(order)
    for new, old in enumerate(order, 1):
        out[old - 1] = new
    return out


@cache
def _needed(kind: str) -> tuple[str, ...]:
    _require(kind)
    count = nodes.STRIP_COUNT[kind]
    paths = [p for i in range(1, count + 1) for p in nodes.strip_nodes(kind, i)]
    if kind in nodes.LINK_NODE:
        paths.append(nodes.LINK_NODE[kind])
    if kind in ("ch", "auxin", "bus"):
        paths += [f"/ch/{i:02d}/{n}" for i in range(1, 33) for n in ("gate", "dyn")]
        paths += [f"/bus/{i:02d}/dyn" for i in range(1, 17)]
    if kind in _OUT_FIRST:
        paths += [p for p in nodes.output_nodes() if _OUT_SRC.match(p)]
    paths += _USERCTRL + [nodes.SAFES_NODE]
    if kind == "ch":
        paths += [f"/headamp/{i:03d}" for i in range(128)]
    elif kind == "bus":
        paths += [p for owner, _ in _senders("bus") for p in _send_nodes(owner, 16)]
        paths += [f"{Strip(k, i).path}/config" for k, c in (("ch", 32), ("auxin", 8)) for i in range(1, c + 1)]
        paths += [f"/fx/{i}/source" for i in range(1, 5)] + ["/config/osc", "/config/talk/A", "/config/talk/B"]
    elif kind == "mtx":
        paths += [p for owner, _ in _senders("mtx") for p in _send_nodes(owner, 6)] + ["/config/osc"]
    elif kind == "dca":
        paths += [f"{Strip(k, i).path}/grp" for k in ("ch", "auxin", "fxrtn", "bus")
                  for i in range(1, nodes.STRIP_COUNT[k] + 1)]
    return tuple(dict.fromkeys(paths))


def needed_nodes(kind: str) -> list[str]:
    """Every node the remap reads or writes (headamp included for ch: linking mirrors gain, so it must be put back)."""
    return list(_needed(kind))


def _senders(kind: str) -> list[tuple[Strip, int]]:
    """Strips that carry per-bus (kind bus) or per-matrix (kind mtx) sends, with their number of sends."""
    if kind == "bus":
        return [(Strip(k, i), 16) for k in ("ch", "auxin", "fxrtn") for i in range(1, nodes.STRIP_COUNT[k] + 1)]
    return [(Strip("bus", i), 6) for i in range(1, 17)] + [(Strip("main", i), 6) for i in (1, 2)]


def _send_nodes(owner: Strip, count: int) -> list[str]:
    return [f"{owner.path}/mix/{j:02d}" for j in range(1, count + 1)]


class _Run:
    def __init__(self, state: State, kind: str, order: list[int]) -> None:
        _require(kind)
        self.state, self.kind, self.order = state, kind, list(order)
        self.n = nodes.STRIP_COUNT[kind]
        if sorted(self.order) != list(range(1, self.n + 1)):
            raise X32Error(f"The order must list every {_NOUN[kind]} from 1 to {self.n} exactly once.")
        self.pos = {old: new for new, old in enumerate(self.order, 1)}
        missing = [p for p in _needed(kind) if p not in state]
        if missing:
            raise X32Error(f"The console state lacks {len(missing)} nodes needed to reorder {kind}, e.g. {missing[:3]}.")
        self.out = {p: state[p] for p in _needed(kind)}
        self.warnings: list[str] = []

    def label(self, kind: str, index: int) -> str:
        return label(self.state, kind, index)

    def shift(self, value: int, first: int) -> int:
        """Where a reference to this kind of strip points after the move; `first` is the value meaning strip 1."""
        if first <= value < first + self.n:
            return first + self.pos[value - first + 1] - 1
        return value

    def patch(self, path: str, index: int, fn: Callable[[str], str]) -> None:
        line = _Line(self.out[path])
        if index < len(line) and (new := fn(line.tok(index))) != line.tok(index):
            line.segs[index][1] = new
            self.out[path] = str(line)

    def patch_int(self, path: str, index: int, first: int) -> None:
        self.patch(path, index, lambda t: str(self.shift(int(t), first)) if t.lstrip("-").isdigit() else t)

    def run(self) -> State:
        self.check_links()
        self.move_strips()
        self.links()
        if self.kind in ("ch", "auxin", "bus"):
            self.key_sources()
        if self.kind in _OUT_FIRST:
            for path in self.out:
                if _OUT_SRC.match(path):
                    self.patch_int(path, 0, _OUT_FIRST[self.kind])
        self.userctrl()
        self.safes()
        if self.kind in ("bus", "mtx"):
            self.sends()
            self.patch_int("/config/osc", 5, 0 if self.kind == "bus" else 20)
        if self.kind == "bus":
            self.bus_references()
        if self.kind == "dca":
            self.dca_groups()
        if self.kind == "ch":
            self.automix()
        return self.out

    # ---- the strips themselves -----------------------------------------------------------------

    def check_links(self) -> None:
        if self.kind not in nodes.LINK_NODE:
            return
        flags = _tokens(self.state, nodes.LINK_NODE[self.kind])
        broken = [a for a in range(1, self.n, 2)
                  if flags[(a - 1) // 2] == "ON" and not (self.pos[a + 1] == self.pos[a] + 1 and self.pos[a] % 2)]
        if broken:
            pairs = "; ".join(f"{self.label(self.kind, a)} + {self.label(self.kind, a + 1)} would land at positions "
                              f"{self.pos[a]} and {self.pos[a + 1]}" for a in broken)
            raise X32Error(f"A linked stereo pair must stay adjacent, in the same order, starting on an odd position, "
                           f"but {pairs}. Move linked pairs as a whole, or unlink them first.")

    def move_strips(self) -> None:
        base = Strip(self.kind, 1).path
        suffixes = [p[len(base):] for p in nodes.strip_nodes(self.kind, 1)]
        for new, old in enumerate(self.order, 1):
            old_path, new_path = Strip(self.kind, old).path, Strip(self.kind, new).path
            for sfx in suffixes:
                self.out[new_path + sfx] = _reroot(self.state[old_path + sfx], old_path + sfx, new_path + sfx)

    def links(self) -> None:
        if self.kind not in nodes.LINK_NODE:
            return
        path = nodes.LINK_NODE[self.kind]
        old, new = _Line(self.state[path]), _Line(self.state[path])
        for q in range(1, self.n // 2 + 1):
            a, b = self.order[2 * q - 2], self.order[2 * q - 1]
            if a % 2 and b == a + 1:
                new.segs[q - 1] = list(old.segs[(a - 1) // 2])
            else:
                new.segs[q - 1][1] = "OFF"
        self.out[path] = str(new)

    # ---- references from other parts of the desk -----------------------------------------------

    def key_sources(self) -> None:
        first = FLAT_BASE[self.kind] + 1
        for i in range(1, 33):
            self.patch_int(f"/ch/{i:02d}/gate", _GATE_KEYSRC, first)
            self.patch_int(f"/ch/{i:02d}/dyn", _DYN_KEYSRC, first)
        for i in range(1, 17):
            self.patch_int(f"/bus/{i:02d}/dyn", _DYN_KEYSRC, first)

    def userctrl(self) -> None:
        base = FLAT_BASE[self.kind]
        unverified: list[str] = []

        def flat(text: str) -> str:
            return f"{self.shift(int(text), base):02d}"

        def convert(text: str, enc: bool) -> str:
            if enc and (m := re.fullmatch(r"([FP])(\d\d)", text)):
                return m[1] + flat(m[2])
            if enc and (m := re.fullmatch(r"S(\d\d)(\d\d)", text)):
                bus = f"{self.shift(int(m[2]), 0):02d}" if self.kind == "bus" and int(m[1]) < 48 else m[2]
                if self.kind in ("bus", "mtx") and 48 <= int(m[1]) <= 71:
                    unverified.append(text)
                return "S" + flat(m[1]) + bus
            if not enc and (m := re.fullmatch(r"([OI])(\d\d)", text)):
                return m[1] + flat(m[2])
            if not enc and (m := re.fullmatch(r"P(\d\d)0(.)", text)):  # y == 0 is a channel page; others are not strips
                return "P" + flat(m[1]) + "0" + m[2]
            return text

        for path in _USERCTRL:
            line = _Line(self.out[path])
            for i in range(len(line)):
                new = convert(unquote(line.tok(i)), path.endswith("enc"))
                if new != unquote(line.tok(i)):
                    line.segs[i][1] = f'"{new}"'
            self.out[path] = str(line)
        if unverified:
            self.warnings.append(f"User controls {', '.join(unverified)} are send encoders on a bus or main. Which "
                                 "send they target was not rewritten; check them on the desk.")

    def bits(self, value: int, first: int) -> int:
        """value with the bits first..first+n-1 permuted: new bit k takes old bit order[k]."""
        new = sum(((value >> (first + old - 1)) & 1) << (first + k) for k, old in enumerate(self.order))
        return (value & ~(((1 << self.n) - 1) << first)) | new

    def safes(self) -> None:
        line = _Line(self.out[nodes.SAFES_NODE])
        if len(line) < 10:
            return
        if self.kind == "ch":
            combined = int(line.tok(5)) | int(line.tok(6)) << 16
            new = self.bits(combined, 0)
            line.segs[5][1], line.segs[6][1] = str(new & 0xFFFF), str(new >> 16)
        else:
            for index, first in _SAFES[self.kind]:
                line.segs[index][1] = str(self.bits(int(line.tok(index)), first))
        self.out[nodes.SAFES_NODE] = str(line)

    def bit_string(self, text: str) -> str:
        if not re.fullmatch(r"%[01]+", text):
            return text
        return f"%{self.bits(int(text[1:], 2), 0):0{len(text) - 1}b}"

    def dca_groups(self) -> None:
        for kind in ("ch", "auxin", "fxrtn", "bus"):
            for i in range(1, nodes.STRIP_COUNT[kind] + 1):
                path = f"{Strip(kind, i).path}/grp"
                self.patch(path, 0, self.bit_string)

    def bus_references(self) -> None:
        for kind, count in (("ch", 32), ("auxin", 8)):
            for i in range(1, count + 1):
                self.patch_int(f"{Strip(kind, i).path}/config", 3, 49)
        for i in range(1, 5):
            for side in (0, 1):
                self.patch(f"/fx/{i}/source", side, lambda t: f"MIX{self.shift(int(t[3:]), 1)}"
                           if re.fullmatch(r"MIX\d+", t) else t)
        for path in ("/config/talk/A", "/config/talk/B"):
            self.patch(path, 3, self.bit_string)

    def automix(self) -> None:
        for new, old in enumerate(self.order, 1):
            group = _tokens(self.state, f"/ch/{old:02d}/automix")[0]
            if group != "OFF" and new != old and new > 8:
                self.warnings.append(f"{self.label('ch', old)} is in automix group {group} but moves to position {new}. "
                                     "Automix only works on channels 1-8.")

    # ---- bus and matrix sends --------------------------------------------------------------------

    def sends(self) -> None:
        """Odd sends read 'on level pan type panFollow', even ones 'on level': pan/type/panFollow belong to the pair."""
        noun = "Buses" if self.kind == "bus" else "Matrices"
        conflicts: dict[int, list[Strip]] = {}
        pan_lost: dict[int, int] = {}
        for owner, count in _senders(self.kind):
            old = [_Line(self.state[p]) for p in _send_nodes(owner, count)]
            for j in range(1, count + 1):
                src = self.order[j - 1]
                segs = [list(s) for s in old[src - 1].segs[:2]]
                if j % 2:
                    other = self.order[j]
                    pa, pb = (src + 1) // 2, (other + 1) // 2
                    pair = old[2 * pa - 2].segs[2:]
                    if pa != pb:
                        extra = old[2 * pb - 2].segs[2:]
                        if [s[1] for s in pair[1:3]] != [s[1] for s in extra[1:3]]:
                            conflicts.setdefault(j, []).append(owner)
                        elif [t[1] for t in pair[:1]] != [t[1] for t in extra[:1]]:
                            pan_lost[j] = pan_lost.get(j, 0) + 1
                    segs += [list(s) for s in pair]
                line = _Line(self.state[f"{owner.path}/mix/{j:02d}"])
                line.segs = segs
                self.out[f"{owner.path}/mix/{j:02d}"] = str(line)
        if conflicts:
            j, owners = next(iter(conflicts.items()))
            a, b = self.order[j - 1], self.order[j]
            shown = ", ".join(self.label(o.kind, o.index) for o in owners[:3]) + (", ..." if len(owners) > 3 else "")
            raise X32Error(
                f"{self.label(self.kind, a)} and {self.label(self.kind, b)} would become the pair at positions "
                f"{j}-{j + 1}, but they come from different pairs and their sends differ in type or pan follow "
                f"(for example on {shown}). {noun} share pan, type and pan follow in odd/even pairs, so these must "
                f"move as whole pairs (1-2, 3-4, ...).")
        for j, lost in pan_lost.items():
            a, b = self.order[j - 1], self.order[j]
            self.warnings.append(
                f"{noun.lower()} {j}-{j + 1} now pair {self.kind} {a} with {self.kind} {b}: a send pair has one pan, "
                f"which follows {self.kind} {a}, so {lost} strips lose the pan they had to {self.kind} {b}. "
                "Moving back will not restore it.")


def remap(state: State, kind: str, order: list[int]) -> State:
    """The new state for needed_nodes(kind) after moving strips as `order` says. Input is not modified."""
    return _Run(state, kind, order).run()


def check(state: State, kind: str, order: list[int]) -> list[str]:
    """Warnings for an order; raises X32Error when it is illegal (bad permutation, split link, split send pair)."""
    run = _Run(state, kind, order)
    run.run()
    return run.warnings if run.order != sorted(run.order) else []


def layout(state: State, target: State, kind: str, order: list[int]) -> list[dict[str, object]]:
    """Positions whose strip changes: [{position, name, moved_from}]."""
    out = []
    for new, old in enumerate(order, 1):
        if new != old:
            name = unquote(_tokens(target, f"{Strip(kind, new).path}/config")[0]).strip()
            out.append({"position": new, "name": name, "moved_from": old})
    return out


# ---- building orders -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    order: list[int]
    brought: list[int]  # strips added because they are linked to one that was asked for


def _identity(kind: str) -> list[int]:
    _require(kind)
    return list(range(1, nodes.STRIP_COUNT[kind] + 1))


def _expand(state: State, kind: str, strips: list[int]) -> tuple[list[int], list[int]]:
    _require(kind)
    n = nodes.STRIP_COUNT[kind]
    bad = [s for s in strips if not 1 <= s <= n]
    if bad:
        raise X32Error(f"There is no {_NOUN[kind]} {bad[0]}: they go from 1 to {n}.")
    if len(set(strips)) != len(strips):
        raise X32Error("A strip is listed twice.")
    listed, block, brought = set(strips), [], []
    for s in strips:
        mate = _partner(state, kind, s)
        if mate is not None and mate not in listed:
            brought.append(mate)
            block += [s, mate] if s % 2 else [mate, s]
        else:
            block.append(s)
    return block, brought


def move(state: State, kind: str, strips: list[int], to: int) -> Plan:
    """Move strips as a block so the first lands at position `to`; the others shift. Linked partners come along."""
    block, brought = _expand(state, kind, strips)
    n = nodes.STRIP_COUNT[kind]
    last = n - len(block) + 1
    if not 1 <= to <= last:
        raise X32Error(f"Position {to} is not possible for {len(block)} strips: the block can start at 1 to {last}.")
    rest = [i for i in range(1, n + 1) if i not in block]

    def build(target: int) -> list[int]:
        return rest[:target - 1] + block + rest[target - 1:]

    try:
        check(state, kind, build(to))
    except X32Error as exc:
        for d in range(1, n):
            for alt in (to - d, to + d):
                if 1 <= alt <= last:
                    try:
                        check(state, kind, build(alt))
                    except X32Error:
                        continue
                    if alt == block[0]:  # that is where the block already is
                        continue
                    raise X32Error(f"{exc} The nearest legal target position is {alt}.{_HINT}") from None
        if len(block) == 1:
            raise X32Error(f"{exc}{_HINT}") from None
        raise
    return Plan(build(to), brought)


def move_singles(state: State, kind: str, strips: list[int], to: int) -> Plan:
    """Like move, but linked pairs keep their positions and only unlinked strips shift around them."""
    order = _identity(kind)
    if any(not 1 <= s <= len(order) for s in [*strips, to]):
        raise X32Error(f"{_NOUN[kind]} numbers go from 1 to {len(order)}.")
    if len(set(strips)) != len(strips):
        raise X32Error("A strip is listed twice.")
    slots = [i for i in order if _partner(state, kind, i) is None]
    for s in [*strips, to]:
        if s not in slots:
            raise X32Error(f"{label(state, kind, s)} is part of a linked pair. With around_pairs, only unlinked strips "
                           f"move, and only to positions held by unlinked strips: {slots}.")
    rest = [i for i in slots if i not in strips]
    at = slots.index(to)
    if at > len(rest):
        raise X32Error(f"{len(strips)} strips do not fit from position {to} on.")
    for slot, old in zip(slots, rest[:at] + strips + rest[at:], strict=True):
        order[slot - 1] = old
    check(state, kind, order)
    return Plan(order, [])


def swap(state: State, kind: str, a: int, b: int) -> Plan:
    """Swap two strips, or two linked pairs (give either member of each pair)."""
    order = _identity(kind)
    n = nodes.STRIP_COUNT[kind]
    if not (1 <= a <= n and 1 <= b <= n):
        raise X32Error(f"{_NOUN[kind]} numbers go from 1 to {n}.")
    if a == b:
        raise X32Error("Pick two different strips to swap.")
    pa, pb = _partner(state, kind, a), _partner(state, kind, b)
    if pa == b:
        raise X32Error(f"{label(state, kind, a)} and {label(state, kind, b)} are one linked pair; swapping them would "
                       "flip the pair, which the console does not allow.")
    if (pa is None) != (pb is None):
        raise X32Error(f"{label(state, kind, a if pa else b)} is linked to a partner but "
                       f"{label(state, kind, b if pa else a)} is not. Swap pair with pair or single with single, "
                       "or use move.")
    if pa is None:
        order[a - 1], order[b - 1] = b, a
        plan = Plan(order, [])
    else:
        lo_a, lo_b = min(a, pa), min(b, pb)
        order[lo_a - 1:lo_a + 1], order[lo_b - 1:lo_b + 1] = [lo_b, lo_b + 1], [lo_a, lo_a + 1]
        plan = Plan(order, [pa, pb])
    check(state, kind, plan.order)
    return plan


def arrange(state: State, kind: str, listed: list[int]) -> Plan:
    """Put the listed strips first, in that order; unlisted ones keep their relative order after them."""
    block, brought = _expand(state, kind, listed)
    order = block + [i for i in _identity(kind) if i not in block]
    check(state, kind, order)
    return Plan(order, brought)
