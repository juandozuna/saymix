"""Show management: scenes, snippets, cues, library presets and safes."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field

from .. import scenes
from ..console import Console, State
from ..osc import X32Error
from ..strips import parse_strip
from ..values import fit_text, parse_line, quote, unquote

Slot = Annotated[int, Field(ge=0, le=99)]
PRESETS = {"channel": ("/-libs/ch", "libchan"), "effect": ("/-libs/fx", "libfx"), "routing": ("/-libs/r", "librout"),
           "monitor": ("/-libs/mon", "libmon")}
PRESET_SCOPE = ("headamp", "config", "gate", "compressor", "eq", "sends")
PARAM_SAFES = {
    "inputs": ("preamp", "config", "eq", "gate_comp", "insert", "groups", "fader_pan", "mute"),
    "mxsends": tuple(f"mix{n}_sends" for n in range(1, 17)),
    "mxbuses": ("sends", "config", "eq", "comp", "insert", "groups", "fader_pan", "mute"),
    "console": ("configuration", "solo", "routing", "outpatch"),
    "chan16": tuple(f"ch{n}" for n in range(1, 17)),
    "chan32": tuple(f"ch{n}" for n in range(17, 33)),
    "return": (*(f"aux{n}" for n in range(1, 9)), *(f"fx{n}{s}" for n in range(1, 5) for s in "lr")),
    "buses": tuple(f"mix{n}" for n in range(1, 17)),
    "lrmtxdca": (*(f"mtx{n}" for n in range(1, 7)), "lr", "mono", *(f"dca{n}" for n in range(1, 9))),
    "effects": tuple(f"fx{n}" for n in range(1, 9)),
}
SCENE_SAFES = ("talkback", "effects", "mixbuses", "chan_process", "configuration", "preamp_ha", "output_patch",
               "routing_io")


def _clean(text: str, limit: int = 12) -> str:
    return fit_text(text, limit)


def _decode(value: int, names: tuple[str, ...]) -> list[str]:
    return [n for i, n in enumerate(names) if value >> i & 1]


def _encode(items: list[str], names: tuple[str, ...], what: str) -> int:
    value = 0
    for item in items:
        key = item.strip().lower()
        if key not in names:
            raise X32Error(f"{item!r} is not a {what} safe. Valid: {', '.join(names)}.")
        value |= 1 << names.index(key)
    return value


def register(mcp: Any, console: Console) -> None:
    def has_data(node: str) -> bool:
        return console.tokens(node)[-1] == "1"

    def wait_until(check: Callable[[], bool], seconds: float = 3.0) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.1)
        return check()

    def require_data(node: str, what: str) -> None:
        if not has_data(node):
            raise X32Error(f"{what} is empty (nothing stored there).")

    def loaded_report(before: State) -> dict[str, Any]:
        """Wait for the console to apply a load, then say what changed in the mix."""
        time.sleep(1.0)
        after = console.take_state(list(before))
        changed = [p for p in after if before[p] != after[p]]
        strips = sorted({m[0] for p in changed if (m := re.match(r"/(?:ch|auxin|fxrtn|bus|mtx|dca)/\d+|/main/(?:st|m)", p))})
        other = sorted({re.match(r"/[^/]+", p)[0] for p in changed if not p.startswith(("/ch/", "/auxin/", "/fxrtn/", "/bus/", "/mtx/", "/dca/", "/main/"))})
        return {"values_changed": len(changed), "strips_changed": strips[:40] + (["..."] if len(strips) > 40 else []),
                "other_areas_changed": other}

    # ---- scenes ----------------------------------------------------------------------------------------------

    @mcp.tool()
    def x32_scenes(
        action: Annotated[Literal["list", "load", "save", "rename", "delete", "copy"], Field(
            description="load recalls a scene into the live mix (changes sound, undoable). save stores the current "
                        "mix; saving or deleting an occupied slot copies the old scene to a free slot first")],
        slot: Annotated[Slot | None, Field(description="Scene number 0-99. save without slot uses the first free slot")] = None,
        name: Annotated[str | None, Field(description="Up to 16 characters, no accents; for save and rename")] = None,
        notes: Annotated[str | None, Field(description="Description, up to 32 characters, no accents; for save")] = None,
        dest: Annotated[Slot | None, Field(description="Target slot of copy; an occupied target is backed up first")] = None,
    ) -> dict[str, Any]:
        """Scenes (the 100 stored mixes). list shows the occupied ones and the current scene. Scene safes of the
        scene still apply on load: what a scene's safes protect is not changed. Text that does not fit is shortened and
        listed under 'adjusted': tell the user, or offer a better short version."""
        if action == "list":
            return {"current": scenes.current_scene(console),
                    "scenes": {str(n): v for n, v in scenes.list_scenes(console).items()}}
        if action == "save":
            return scenes.save_scene(console, slot, name, notes)
        if slot is None:
            raise X32Error(f"{action} needs a slot.")
        node = f"/-show/showfile/scene/{slot:03d}"
        require_data(node, f"Scene {slot}")
        tokens = parse_line(console.read(node))[1]
        info = {"slot": slot, "name": unquote(tokens[0]), "notes": unquote(tokens[1])}
        if action == "load":
            before = console.take_state()
            result = console.command("/load", "scene", slot, label=f"Load scene {slot} {info['name']!r}",
                                     before=before, expect_status=True)
            return {**result, **info, "scene_safes": tokens[2], **loaded_report(before),
                    "current": scenes.current_scene(console)}
        if action == "rename":
            if not name:
                raise X32Error("rename needs a name.")
            title = _clean(name, scenes.NAME_LIMIT)
            if not title:
                raise X32Error(f"The name {name!r} has no characters the console can store.")
            result = console.command("/rename", "scene", slot, title, label=f"Rename scene {slot}", expect_status=True)
            if not wait_until(lambda: unquote(console.tokens(node)[0]) == title):
                raise X32Error(f"Scene {slot} still shows its old name. Check it on the desk.")
            adjusted = {"adjusted": {"name": {"asked": name, "stored": title}}} if title != name else {}
            return {**result, "slot": slot, "was": info["name"], "name": title, **adjusted}
        if action == "delete":
            backup = scenes.backup_scene(console, slot)
            result = console.command("/delete", "scene", slot, label=f"Delete scene {slot} {info['name']!r}", expect_status=True)
            gone = wait_until(lambda: not has_data(node))
            return {**result, **info, "backup_slot": backup, "deleted": gone}
        if dest is None or dest == slot:
            raise X32Error("copy needs a dest slot different from the source.")
        backup = scenes.backup_scene(console, dest) if has_data(f"/-show/showfile/scene/{dest:03d}") else None
        result = console.command("/copy", "scene", slot, dest, label=f"Copy scene {slot} to {dest}", expect_status=True)
        done = wait_until(lambda: has_data(f"/-show/showfile/scene/{dest:03d}"))
        return {**result, **info, "dest": dest, "dest_previous_version_copied_to": backup, "copied": done}

    # ---- snippets --------------------------------------------------------------------------------------------

    @mcp.tool()
    def x32_snippets(
        action: Annotated[Literal["list", "load", "save", "rename", "delete"], Field(
            description="load applies the snippet's part of the mix (undoable). save stores the current mix through "
                        "the snippet's own filters (set on the desk or with x32_write)")],
        slot: Annotated[Slot | None, Field(description="Snippet number 0-99; save without slot uses the first free")] = None,
        name: Annotated[str | None, Field(description="12 characters; for save and rename")] = None,
        overwrite: Annotated[bool, Field(description="Allow save to replace a snippet and delete to remove one; "
                             "snippets cannot be backed up")] = False,
    ) -> dict[str, Any]:
        """Snippets: partial mixes (selected strips and sections). list shows the stored ones."""
        base = "/-show/showfile/snippet"
        if action == "list":
            lines = console.read_many(f"{base}/{n:03d}" for n in range(100))
            rows = {str(n): unquote(parse_line(lines[f"{base}/{n:03d}"])[1][0]) for n in range(100)
                    if parse_line(lines[f"{base}/{n:03d}"])[1][-1] == "1"}
            return {"snippets": rows}
        free = next((n for n in range(100) if not has_data(f"{base}/{n:03d}")), None) if slot is None else None
        if action == "save" and slot is None:
            if free is None or not name:
                raise X32Error("save without slot needs a name and a free slot.")
            slot = free
        if slot is None:
            raise X32Error(f"{action} needs a slot.")
        node = f"{base}/{slot:03d}"
        occupied = has_data(node)
        if action != "save":
            require_data(node, f"Snippet {slot}")
        if occupied and action in ("save", "delete") and not overwrite:
            raise X32Error(f"Snippet {slot} is in use and cannot be backed up. Repeat with overwrite=true to "
                           f"{'replace' if action == 'save' else 'delete'} it.")
        if action == "load":
            before = console.take_state()
            result = console.command("/load", "snippet", slot, label=f"Load snippet {slot}", before=before,
                                     expect_status=True)
            return {**result, "slot": slot, **loaded_report(before)}
        if action == "save":
            title = _clean(name) if name else unquote(console.tokens(node)[0])
            result = console.command("/save", "snippet", slot, title, label=f"Save snippet {slot}", expect_status=True)
            return {**result, "slot": slot, "name": title}
        if action == "rename":
            if not name:
                raise X32Error("rename needs a name.")
            result = console.command("/rename", "snippet", slot, _clean(name), label=f"Rename snippet {slot}",
                                     expect_status=True)
            return {**result, "slot": slot, "name": _clean(name)}
        result = console.command("/delete", "snippet", slot, label=f"Delete snippet {slot}", expect_status=True)
        return {**result, "slot": slot}

    # ---- cues ------------------------------------------------------------------------------------------------

    def cue_rows() -> dict[int, dict[str, Any]]:
        lines = console.read_many(f"/-show/showfile/cue/{n:03d}" for n in range(100))
        rows = {}
        for n in range(100):
            t = parse_line(lines[f"/-show/showfile/cue/{n:03d}"])[1]
            if int(t[0]) > 0:
                numb = int(t[0])
                rows[n] = {"cue": f"{numb // 100}.{numb // 10 % 10}.{numb % 10}", "name": unquote(t[1]),
                           "skip": t[2] == "1", "scene": int(t[3]), "snippet": int(t[4])}
        return rows

    @mcp.tool()
    def x32_cues(
        action: Annotated[Literal["list", "go", "add", "edit"], Field(
            description="go recalls the cue's scene/snippet (undoable). add creates a cue; edit changes a listed one")],
        position: Annotated[Slot | None, Field(description="Position in the cue list (the number shown by list), "
                            "for go and edit")] = None,
        cue_number: Annotated[str | None, Field(description="For add: cue number like '1', '2.5' or '12.5.2'")] = None,
        name: str | None = None,
        scene: Annotated[int | None, Field(ge=-1, le=99, description="Scene to attach; -1 none")] = None,
        snippet: Annotated[int | None, Field(ge=-1, le=99, description="Snippet to attach; -1 none")] = None,
        skip: Annotated[bool | None, Field(description="Skip this cue when stepping")] = None,
    ) -> dict[str, Any]:
        """The show's cue list: cues call a scene and/or snippet. Deleting cues is only possible on the desk."""
        rows = cue_rows()
        if action == "list":
            return {"cues": {str(n): v for n, v in rows.items()}}
        if action == "add":
            if not cue_number or not name:
                raise X32Error("add needs cue_number and name.")
            digits = cue_number.split(".")
            if len(digits) > 3 or not all(d.isdigit() for d in digits):
                raise X32Error("cue_number looks like '12', '12.5' or '12.5.2'.")
            major, minor, patch = [int(d) for d in digits] + [0] * (3 - len(digits))
            if major > 500 or minor > 9 or patch > 9:
                raise X32Error("Cue numbers go up to 500, with single-digit sub-numbers.")
            result = console.command("/add", "cue", major * 100 + minor * 10 + patch, _clean(name),
                                     label=f"Add cue {cue_number} {name!r}")
            wanted = f"{major}.{minor}.{patch}"

            def find() -> int | None:
                return next((n for n, r in cue_rows().items() if r["cue"] == wanted), None)

            if not wait_until(lambda: find() is not None):
                raise X32Error("The cue was sent but does not show in the cue list. Check the desk.")
            position = find()
            rows = cue_rows()
            if scene is None and snippet is None:
                return {**result, "position": position}
        if position is None or position not in rows:
            raise X32Error(f"Position {position} is not a cue. Use action list. Positions: {list(rows)}.")
        if action == "go":
            before = console.take_state()
            result = console.command("/-action/gocue", position, label=f"Go cue {rows[position]['cue']}", before=before)
            return {**result, "cue": rows[position], **loaded_report(before)}
        base = f"/-show/showfile/cue/{position:03d}"
        lines = [line for line in (
            None if name is None else f"{base}/name {quote(name)}", None if scene is None else f"{base}/scene {scene}",
            None if snippet is None else f"{base}/bit {snippet}", None if skip is None else f"{base}/skip {int(skip)}")
            if line]
        if not lines:
            raise X32Error("Nothing to set: give name, scene, snippet or skip.")
        return console.write(lines, f"Edit cue {rows[position]['cue']}")

    # ---- presets ---------------------------------------------------------------------------------------------

    def preset_rows(node_base: str) -> dict[str, str]:
        lines = console.read_many(f"{node_base}/{n:03d}" for n in range(1, 101))
        rows = {}
        for n in range(1, 101):
            t = parse_line(lines[f"{node_base}/{n:03d}"])[1]
            if t and t[-1] == "1":
                rows[str(n)] = next((unquote(x) for x in t if x.startswith('"')), "")
        return rows

    @mcp.tool()
    def x32_presets(
        library: Literal["channel", "effect", "routing", "monitor"],
        action: Annotated[Literal["list", "load", "save", "rename", "delete"], Field(
            description="load applies a preset (undoable). save stores the current state of a channel or effect slot, "
                        "or of the routing")],
        slot: Annotated[int | None, Field(ge=1, le=100, description="Preset number 1-100; save without slot uses the "
                        "first free")] = None,
        name: Annotated[str | None, Field(description="Preset name, for save and rename")] = None,
        strip: Annotated[str | None, Field(description="Channel library: the strip to load into or save from, "
                         "e.g. 'ch 3'")] = None,
        effect_slot: Annotated[int | None, Field(ge=1, le=8, description="Effect library: slot to load into or save from")] = None,
        scope: Annotated[list[Literal["headamp", "config", "gate", "compressor", "eq", "sends"]] | None, Field(
            description="Channel load: parts to apply (default all except headamp)")] = None,
        confirm: Annotated[bool, Field(description="Needed to overwrite or delete an occupied preset; this cannot "
                           "be undone or backed up")] = False,
    ) -> dict[str, Any]:
        """Library presets of the desk: channel strips, effects, routing and monitor/AES. Library presets are
        numbered 1-100 here as on the console screen."""
        node_base, cmd = PRESETS[library]
        if action == "list":
            return {"library": library, "presets": preset_rows(node_base)}
        if slot is None and action != "save":
            raise X32Error(f"{action} needs a slot.")
        if slot is None:
            used = {int(k) for k in preset_rows(node_base)}
            slot = next((n for n in range(1, 101) if n not in used), None)
            if slot is None:
                raise X32Error("All 100 preset slots are in use.")
        node = f"{node_base}/{slot:03d}"
        occupied = has_data(node)
        if action != "save":
            require_data(node, f"{library} preset {slot}")
        if occupied and action in ("save", "delete") and not confirm:
            raise X32Error(f"{library} preset {slot} is in use. Repeat with confirm=true to "
                           f"{'overwrite' if action == 'save' else 'delete'} it; this cannot be undone.")
        index = slot - 1
        if action == "load":
            extra: list[int] = []
            if library == "channel":
                if not strip:
                    raise X32Error("Loading a channel preset needs the target strip.")
                bits = {n: 1 << i for i, n in enumerate(PRESET_SCOPE)}
                chosen = scope or [s for s in PRESET_SCOPE if s != "headamp"]
                extra = [parse_strip(strip, "ch", "auxin", "fxrtn", "bus", "mtx", "main").flat, sum(bits[s] for s in chosen)]
            elif library == "effect":
                if effect_slot is None:
                    raise X32Error("Loading an effect preset needs effect_slot.")
                extra = [effect_slot - 1]
            before = console.take_state()
            result = console.command("/load", cmd, index, *extra, label=f"Load {library} preset {slot}", before=before,
                                     expect_status=True)
            return {**result, "slot": slot, **loaded_report(before)}
        if action == "save":
            if not name:
                raise X32Error("save needs a name.")
            extra = []
            if library == "channel":
                if not strip:
                    raise X32Error("Saving a channel preset needs the source strip.")
                extra = [parse_strip(strip, "ch", "auxin", "fxrtn", "bus", "mtx", "main").flat]
            elif library == "effect":
                if effect_slot is None:
                    raise X32Error("Saving an effect preset needs effect_slot.")
                extra = [effect_slot - 1]
            result = console.command("/save", cmd, index, _clean(name), *extra, label=f"Save {library} preset {slot}",
                                     expect_status=True)
            return {**result, "slot": slot, "name": _clean(name)}
        if action == "rename":
            if not name:
                raise X32Error("rename needs a name.")
            result = console.command("/rename", cmd, index, _clean(name), label=f"Rename {library} preset {slot}",
                                     expect_status=True)
            return {**result, "slot": slot, "name": _clean(name)}
        result = console.command("/delete", cmd, index, label=f"Delete {library} preset {slot}", expect_status=True)
        return {**result, "slot": slot}

    # ---- safes -----------------------------------------------------------------------------------------------

    @mcp.tool()
    def x32_safes(
        param_safes: Annotated[dict[str, list[str]] | None, Field(description="Group -> the items that are safe "
                               "(replaces the whole group; [] clears it). Groups and items: " + "; ".join(
                                   f"{g}: {', '.join(v)}" for g, v in PARAM_SAFES.items()))] = None,
        scene: Annotated[Slot | None, Field(description="Scene whose own safes to show or change")] = None,
        scene_safes: Annotated[list[str] | None, Field(description="Safe areas stored with the scene (replaces): "
                               + ", ".join(SCENE_SAFES))] = None,
    ) -> dict[str, Any]:
        """Scene safes protect parts of the mix from being changed when a scene, cue or snippet is loaded. Shows the
        global parameter and channel safes (applied on every recall) and, with scene, that scene's safe areas.
        Without values to set, only reads."""
        lines = []
        for group, items in (param_safes or {}).items():
            if group not in PARAM_SAFES:
                raise X32Error(f"Unknown safe group {group!r}. Valid: {', '.join(PARAM_SAFES)}.")
            lines.append(f"/-show/showfile/show/{group} {_encode(items, PARAM_SAFES[group], group)}")
        if scene_safes is not None:
            if scene is None:
                raise X32Error("scene_safes needs scene.")
            bits = _encode(scene_safes, SCENE_SAFES, "scene") << 1
            lines.append(f"/-show/showfile/scene/{scene:03d}/safes %{bits:09b}")
        result = console.write(lines, "Scene safes") if lines else {}
        state = console.read_many(f"/-show/showfile/show/{g}" for g in PARAM_SAFES)
        out: dict[str, Any] = {"param_safes": {g: _decode(int(parse_line(state[f'/-show/showfile/show/{g}'])[1][0]), PARAM_SAFES[g])
                                               for g in PARAM_SAFES}}
        if scene is not None:
            token = console.tokens(f"/-show/showfile/scene/{scene:03d}")[2]
            out["scene_safes"] = _decode(int(token.lstrip("%") or "0", 2) >> 1, SCENE_SAFES)
        return {**result, **out}

