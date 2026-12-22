"""Escape hatches for anything the other tools do not cover: raw reads, raw writes and typed commands."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..console import Console, normalise
from ..osc import X32Error, X32Timeout
from .overview import READ

MAX_ITEMS = 300
COMMANDS = {"/save", "/load", "/delete", "/rename", "/copy", "/add"}
STATUS_COMMANDS = COMMANDS - {"/add"}
COMMAND_PREFIXES = ("/-action", "/-stat", "/-urec", "/-undo")
PARAMETER_PREFIXES = ("/ch", "/auxin", "/fxrtn", "/bus", "/mtx", "/main", "/dca", "/fx", "/outputs", "/headamp",
                      "/config", "/-prefs", "/-show", "/-libs", "/-insert", "/-ha")
CHANGES_THE_MIX = {"/load", "/-action/goscene", "/-action/gocue", "/-action/gosnippet", "/-action/doundo"}
SLOT_NODE = {"scene": ("/-show/showfile/scene/{:03d}", 0, "x32_scenes"), "snippet": ("/-show/showfile/snippet/{:03d}", 0, "x32_snippets"),
             "libchan": ("/-libs/ch/{:03d}", 1, "x32_presets"), "libfx": ("/-libs/fx/{:03d}", 1, "x32_presets"),
             "librout": ("/-libs/r/{:03d}", 1, "x32_presets"), "libmon": ("/-libs/mon/{:03d}", 1, "x32_presets")}


def register(mcp: Any, console: Console) -> None:
    @mcp.tool(annotations=READ)
    def x32_read(
        paths: Annotated[list[str], Field(description="Nodes or single parameters, e.g. ['/ch/01/mix', "
                                          "'/ch/01/mix/fader', '/-stat/solo']")],
    ) -> dict[str, Any]:
        """Read any console nodes as their text lines (values in display form: dB, Hz, ON/OFF, enum names, %bitmaps).
        Missing parameters are listed under 'missing'. Up to 300 paths."""
        if len(paths) > MAX_ITEMS:
            raise X32Error(f"Read at most {MAX_ITEMS} paths at a time.")
        wanted = list(dict.fromkeys(normalise(p) for p in paths))
        found: dict[str, str] = {}
        missing = []
        with console.link.lock:
            found = console.link.nodes(wanted)
            for path in wanted:
                if path not in found:
                    try:
                        found[path] = console.read(path)
                    except X32Timeout:
                        raise
                    except X32Error:
                        missing.append(path)
        return {"values": {p: found[p] for p in wanted if p in found}, "missing": missing}

    @mcp.tool()
    def x32_write(
        lines: Annotated[list[str], Field(description="Node lines such as '/ch/01/mix/fader -5.0', "
                                          "'/ch/01/config/name \"Kick\"', '/ch/01/eq/1 PEQ 100 +3.0 1.0'")],
        label: Annotated[str, Field(description="Short description for the history")],
    ) -> dict[str, Any]:
        """Write any parameter in node text format (dB as -5.0 or -oo, ON/OFF, enum names, %0101 bitmaps, quoted
        strings; a leaf line sets one value, a node line sets all its values in order). Reads back and verifies; read
        'problems' in the result. Undoable with x32_undo, including side effects on linked strips."""
        if not lines or len(lines) > MAX_ITEMS:
            raise X32Error(f"Give 1 to {MAX_ITEMS} lines.")
        bad = [line for line in lines if not line.startswith("/")]
        if bad:
            raise X32Error(f"Lines must start with '/': {bad[:3]}")
        return console.write(lines, label)

    def occupied(kind: str, slot: Any) -> bool:
        template, base, _ = SLOT_NODE[kind]
        return console.tokens(template.format(int(slot) + base))[-1] == "1"

    @mcp.tool()
    def x32_command(
        address: Annotated[str, Field(description="e.g. '/-action/gocue', '/-action/clearsolo', '/load', '/rename'")],
        args: Annotated[list[str | int | float] | None, Field(description="Typed arguments: whole numbers are sent as "
                        "ints, decimals as floats, text as strings")] = None,
    ) -> dict[str, Any]:
        """Send a typed OSC command: /-action/..., /-stat/..., /-urec/..., /-undo/... or /save /load /delete /rename
        /copy /add with their arguments (e.g. '/load', ['snippet', 3]). Loads take a snapshot first so x32_undo works.
        Saving, copying over or deleting a stored scene, snippet or preset that is in use is refused: use x32_scenes,
        x32_snippets or x32_presets. Mix parameters are refused: use x32_write, the only way that can be undone."""
        path = normalise(address)
        values = list(args or [])
        if path.startswith(PARAMETER_PREFIXES):
            raise X32Error(f"{path} is a parameter, not a command. Use x32_write ('{path} <value>'): only x32_write "
                           "verifies the change and records it for x32_undo.")
        if path not in COMMANDS and not path.startswith(COMMAND_PREFIXES):
            raise X32Error(f"{path} is not a known command. Allowed: {', '.join(sorted(COMMANDS))} and addresses "
                           f"under {', '.join(COMMAND_PREFIXES)}.")
        if path in ("/save", "/delete", "/copy") and values and values[0] in SLOT_NODE:
            kind = str(values[0])
            target = values[2] if path == "/copy" and len(values) > 2 else values[1] if len(values) > 1 else None
            if not isinstance(target, int) or not 0 <= target <= 99:
                raise X32Error(f"{path} {kind} needs a whole slot number from 0 to 99, not {target!r}.")
            if occupied(kind, target):
                raise X32Error(f"The {kind} in slot {target} is in use, so this would overwrite or delete it. Use "
                               f"{SLOT_NODE[kind][2]}, which makes a backup or asks for confirmation first.")
        before = console.take_state() if path in CHANGES_THE_MIX else None
        return console.command(path, *values, label=f"Command {path} {values}", before=before,
                               expect_status=path in STATUS_COMMANDS)

