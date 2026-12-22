"""Saving scenes without ever losing the one that was there."""

from __future__ import annotations

import re
import time
from typing import Any

from .console import Console
from .osc import X32Error
from .values import unquote

_BASE = "/-show/showfile/scene"


def list_scenes(console: Console) -> dict[int, dict[str, str]]:
    """Occupied scene slots: {slot: {"name", "notes"}}."""
    lines = console.read_many(f"{_BASE}/{n:03d}" for n in range(100))
    out = {}
    for n in range(100):
        tokens = re.findall(r'"[^"]*"|\S+', lines[f"{_BASE}/{n:03d}"].partition(" ")[2])
        if tokens[-1] == "1":
            out[n] = {"name": unquote(tokens[0]), "notes": unquote(tokens[1])}
    return out


def current_scene(console: Console) -> int | None:
    """Slot of the scene the console considers current, or None when it has none."""
    slot = int(console.tokens("/-show/prepos/current")[0])
    return slot if 0 <= slot <= 99 else None


def _wait_for(console: Console, slot: int, name: str) -> None:
    for _ in range(30):
        if list_scenes(console).get(slot, {}).get("name") == name:
            return
        time.sleep(0.1)
    raise X32Error(f"Scene {slot} was sent to the console but did not show up as {name!r}. Check it on the desk.")


def backup_scene(console: Console, slot: int) -> int:
    """Copy an occupied scene to the highest free slot and return that slot."""
    scenes = list_scenes(console)
    if slot not in scenes:
        raise X32Error(f"Scene {slot} is empty.")
    free = next((n for n in range(99, 0, -1) if n not in scenes), None)
    if free is None:
        raise X32Error("All 100 scene slots are in use, so the old scene cannot be backed up. Delete one first.")
    console.command("/copy", "scene", slot, free, label=f"Back up scene {slot} to {free}", expect_status=True)
    _wait_for(console, free, scenes[slot]["name"])
    return free


def save_scene(console: Console, slot: int | None, name: str | None = None, notes: str | None = None) -> dict[str, Any]:
    """Save the current mix as a scene.

    slot None creates a new scene in the first free slot (a name is required). An occupied slot is updated: its old
    version is first copied to a free slot, and its name and notes are kept unless new ones are given.
    """
    with console.link.lock:  # another client must not take the slot between looking and saving
        return _save_scene(console, slot, name, notes)


def _save_scene(console: Console, slot: int | None, name: str | None, notes: str | None) -> dict[str, Any]:
    scenes = list_scenes(console)
    backup = None
    if slot is None:
        if not name:
            raise X32Error("A new scene needs a name.")
        slot = next((n for n in range(1, 100) if n not in scenes), None)
        if slot is None:
            raise X32Error("All 100 scene slots are in use.")
    elif not 0 <= slot <= 99:
        raise X32Error("Scenes go from 0 to 99.")
    elif slot in scenes:
        name = name or scenes[slot]["name"]
        notes = scenes[slot]["notes"] if notes is None else notes
        backup = backup_scene(console, slot)
    if not name:
        raise X32Error(f"Scene {slot} is empty, so it needs a name.")
    name, notes = (re.sub(r'["\x00-\x1f]', "'", s) for s in (name, notes or ""))
    console.command("/save", "scene", slot, name, notes, label=f"Save scene {slot} {name!r}", expect_status=True)
    _wait_for(console, slot, name)
    return {"scene": slot, "name": name, "previous_version_copied_to": backup}
