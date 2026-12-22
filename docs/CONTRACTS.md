# Contracts for contributors

Read `console.py`, `nodes.py`, `values.py`, `strips.py`, `server.py` first. They are finished; do not edit them.

## Tool modules
- One file per module in `src/x32_mcp/tools/`, exposing `register(mcp, console)`.
- Tools are sync `def` functions named `x32_*`, with precise type hints (`Literal`, `Annotated[..., Field(...)]`) and a
  short docstring saying what the tool does, units and ranges. Agents only see the name, schema and docstring.
- Change parameters only with `console.write([...lines], label)`. It guards, verifies, journals and enables undo. Return
  its result (or a dict containing it) so that `problems` reaches the agent.
- Prefer leaf writes (`/ch/01/mix/fader -5.0`) so unrelated values are never touched. Values use node text format:
  dB `-5.0` or `-oo`, `ON`/`OFF`, enum names, `%0101` bitmaps, quoted strings through `values.quote`.
- Triggers (`/-action/...`, `/save`, `/load`, `/copy`, `/delete`, `/rename`, `/add`) use `console.command`. Pass
  `before=console.take_state()` when the command changes the mix (scene, snippet, cue, preset or routing load).
- Raise `X32Error` with a sentence the agent can act on. Validate ranges before writing.
- Do not swallow exceptions, do not print to stdout, add no dependencies.

## Desk facts, measured on an X32 with firmware 4.06
- The console echoes every `/` line, even invalid ones, and silently ignores invalid values or addresses.
- Strings cannot contain a double quote. Strip names hold 12 characters.
- Scene names hold 16 characters (longer ones are cut silently) and notes 32. `/save` is refused when the notes are much
  longer, and `/save` and `/rename` are refused when the text has accents. Use `values.fit_text`.
- Switching a stereo link ON copies odd onto even and changes pans. Linked strips mirror later writes.
- An FX insert belongs to one strip. Assigning it elsewhere sets the previous owner to OFF.
- Gate and dynamics `keysrc` refer to CHANNELS, not inputs: 0 self/off, 1-32 ch, 33-40 aux, 41-48 fx rtn, 49-64 bus.
- `config/source` refers to INPUTS (1-32 in, 33-38 aux, 39-40 USB, 41-48 fx rtn, 49-64 bus).
- Fader text has 0.1 dB resolution. A full state read (2110 nodes) takes about 1 s; one write about 5 ms.
- `/-show/prepos/current` can be -1, meaning no current scene.

## Scenes
Use `scenes.save_scene`, `scenes.backup_scene`, `scenes.list_scenes`. Never call `/save scene` or `/delete scene` on an
occupied slot without `backup_scene` first.
