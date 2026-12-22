"""Tools that move strips to new positions while the mix keeps sounding the same."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field

from .. import nodes, reorder, scenes
from ..console import Console
from ..osc import X32Error
from ..strips import Strip, parse_strip

Save = Annotated[Literal["no", "update_scene", "new_scene"], Field(
    description="Also save the result as a scene: 'update_scene' overwrites scene `scene` (default: the current "
                "scene; its old version is backed up first), 'new_scene' creates one named `scene_name`.")]
DryRun = Annotated[bool, Field(description="True: only show what would change, touch nothing.")]
SceneSlot = Annotated[int | None, Field(description="Scene slot 0-99 for save='update_scene'.")]
SceneName = Annotated[str | None, Field(description="Name (up to 16 characters, no accents) of the new scene for save='new_scene'.")]

_STALE = ("These saved scenes still hold the old order: loading one of them brings the old order back, so save the "
          "ones you use again (or update them) if you want to keep the new order.")


def _parse(texts: list[str]) -> tuple[str, list[int]]:
    strips = [parse_strip(t) for t in texts]
    kinds = {s.kind for s in strips}
    if len(kinds) != 1:
        raise X32Error("Strips of different kinds cannot be mixed: channels, aux inputs, buses, matrices and DCAs have "
                       "different processing. Move one kind at a time.")
    return kinds.pop(), [s.index for s in strips]


def _target_scene(console: Console, save: str, scene: int | None, scene_name: str | None) -> int | None:
    """Check the scene request before anything changes; return the slot to update (None for a new scene)."""
    if save == "no":
        return None
    existing = scenes.list_scenes(console)
    if save == "new_scene":
        if not (scene_name or "").strip():
            raise X32Error("save='new_scene' needs scene_name.")
        if all(n in existing for n in range(1, 100)):
            raise X32Error("All scene slots are in use, so a new scene cannot be saved. Delete one first.")
        return None
    slot = scenes.current_scene(console) if scene is None else scene
    if slot is None:
        raise X32Error("The console has no current scene. Say which scene to update with scene=0-99, or use "
                       f"save='new_scene' with scene_name. Occupied slots: {sorted(existing)}.")
    if slot not in existing:
        raise X32Error(f"Scene {slot} is empty. Choose an occupied slot ({sorted(existing)}) or use save='new_scene'.")
    return slot


def _execute(console: Console, kind: str, build: Callable[[dict[str, str]], reorder.Plan], what: str,
             dry_run: bool, save: str, scene: int | None, scene_name: str | None) -> dict[str, Any]:
    with console.link.lock:
        slot = _target_scene(console, save, scene, scene_name)
        state = console.take_state()
        plan = build(state)
        warnings = reorder.check(state, kind, plan.order)
        target = reorder.remap(state, kind, plan.order)
        count = nodes.STRIP_COUNT[kind]
        result: dict[str, Any] = {
            "kind": kind,
            "new_layout": reorder.layout(state, target, kind, plan.order),
            "brought_along_by_links": [reorder.label(state, kind, i) for i in plan.brought],
            "warnings": warnings,
        }
        if plan.order == list(range(1, count + 1)):
            result |= {"changed": False, "message": "The strips are already in this order; nothing was moved."}
            if save != "no" and not dry_run:
                result["scene"] = scenes.save_scene(console, slot, scene_name if save == "new_scene" else None)
            return result
        if dry_run:
            return {**result, "dry_run": True, "changed": False}
        snapshot = console.save_snapshot(f"before-reorder-{kind}", state)
        changed = [Strip(kind, i).path for i in range(1, count + 1)
                   if any(state[p] != target[p] for p in nodes.strip_nodes(kind, i))]
        done = console.change_state(target, f"Reorder {kind}: {what}", [] if kind == "dca" else changed)
        result |= {"changed": True, "change_id": done["change_id"], "nodes_changed": done["nodes_changed"],
                   "verified": done["verified"], "snapshot": snapshot}
        saved = None
        if save != "no":
            try:
                saved = {"saved": True, **scenes.save_scene(console, slot, scene_name if save == "new_scene" else None)}
            except X32Error as exc:
                saved = {"saved": False, "error": f"The reorder succeeded but saving the scene failed: {exc}"}
            result["scene"] = saved
        try:
            held = scenes.list_scenes(console)
        except X32Error:
            held = {}
        kept = saved.get("scene") if saved and saved["saved"] else None
        result["scenes_with_old_order"] = [{"scene": n, "name": v["name"]} for n, v in held.items() if n != kept]
        result["note"] = _STALE
        return result


def register(mcp: Any, console: Console) -> None:
    @mcp.tool()
    def x32_move_strips(strips: Annotated[list[str], Field(description="Strips of ONE kind, e.g. ['ch 5', 'ch 6'].")],
                        to: Annotated[int, Field(description="New position of the first strip (1-based).")],
                        around_pairs: Annotated[bool, Field(
                            description="True: linked pairs keep their positions and only unlinked strips shift. Use "
                                        "it to move single strips on a desk with many stereo pairs.")] = False,
                        dry_run: DryRun = False, save: Save = "no", scene: SceneSlot = None,
                        scene_name: SceneName = None) -> dict[str, Any]:
        """Move channels, aux inputs, buses, matrices or DCAs as a block so the first lands at position `to`.

        The others shift to make room. The whole strip moves with everything that refers to it (sends, key
        sources, direct outs, user controls, scene safes, DCA assignments), so the mix sounds the same; inputs are
        not re-plugged. A stereo-linked partner comes along automatically. Pairs must stay adjacent starting on an
        odd position; otherwise the error names the nearest legal target. FX returns cannot be reordered. The
        affected strips are muted briefly. Use dry_run first.
        """
        kind, indexes = _parse(strips)
        return _execute(console, kind, lambda st: (reorder.move_singles if around_pairs else reorder.move)(st, kind, indexes, to),
                        f"move {', '.join(strips)} to {to}", dry_run, save, scene, scene_name)

    @mcp.tool()
    def x32_swap_strips(a: Annotated[str, Field(description="First strip, e.g. 'ch 3'.")],
                        b: Annotated[str, Field(description="Second strip of the same kind, e.g. 'ch 9'.")],
                        dry_run: DryRun = False, save: Save = "no", scene: SceneSlot = None,
                        scene_name: SceneName = None) -> dict[str, Any]:
        """Swap two strips of the same kind, or two stereo-linked pairs (give either member of each pair).

        Everything that refers to the strips follows them, as in x32_move_strips. A linked strip cannot be swapped
        with an unlinked one; use x32_move_strips for that.
        """
        kind, (ia, ib) = _parse([a, b])
        return _execute(console, kind, lambda st: reorder.swap(st, kind, ia, ib), f"swap {a} and {b}",
                        dry_run, save, scene, scene_name)

    @mcp.tool()
    def x32_set_order(kind: Annotated[Literal["ch", "auxin", "bus", "mtx", "dca"],
                                      Field(description="Kind of strip. FX returns cannot be reordered.")],
                      order: Annotated[list[int], Field(description="Current numbers in the wanted sequence, e.g. "
                                                        "[3, 1, 2] puts what is now strip 3 first.")],
                      dry_run: DryRun = False, save: Save = "no", scene: SceneSlot = None,
                      scene_name: SceneName = None) -> dict[str, Any]:
        """Arrange strips of one kind: `order` lists current numbers in the wanted sequence.

        A partial list is fine: listed strips come first, the rest keep their relative order after them. Linked
        partners are added next to the listed strip. Everything that refers to the strips follows them, as in
        x32_move_strips.
        """
        return _execute(console, kind, lambda st: reorder.arrange(st, kind, order), f"set order {order}",
                        dry_run, save, scene, scene_name)

