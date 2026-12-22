# X32 MCP

Lets AI agents control a Behringer X32 / Midas M32 over the network (OSC, UDP 10023): reorder channels, mix, patch,
manage scenes, and reach every other parameter.

Status: checked on an X32 with firmware 4.06: reading, single writes, undo, scene saving, renaming, bus sends and
reordering (a full 32-channel move kept every source and send). The remaining tools have only run against the simulator,
and no M32 has been tested; try them first when nothing is live.

**Changes reach the PA immediately. There are no confirmations.** Every change is verified, logged and can be undone.

## Run

```sh
X32_HOST=192.168.1.50 uv run x32-mcp
```

| Variable | Meaning |
|---|---|
| `X32_HOST` | IP address of the console (required) |
| `X32_PORT` | UDP port, default 10023 |
| `X32_DATA_DIR` | Change log and snapshots, default `~/.x32_mcp` |
| `X32_ALLOW_DESTRUCTIVE` | `1` allows factory reset, SD card format, deleting recordings and markers, and IP changes |

Example client entry (Claude, Cursor, Gemini):

```json
{"mcpServers": {"x32": {"command": "uv", "args": ["run", "--directory", "/path/to/x32_mcp", "x32-mcp"],
                        "env": {"X32_HOST": "192.168.1.50"}}}}
```

## Reordering

The X32 has no "move channel" command, so the server rewrites the strips and everything that refers to them: stereo
links, gate and compressor key sources, direct outs, user controls, scene safes, bus and matrix sends, DCA groups.
Audio follows: nothing has to be re-plugged. The moving strips are muted while they are rewritten; the result is read
back and rolled back if it does not match.

- `x32_move_strips`, `x32_swap_strips`, `x32_set_order`, all with `dry_run`.
- Linked pairs move together and must start on an odd position. `around_pairs` keeps pairs in place instead.
- `save` updates a scene (its old version is copied to a free slot first) or creates a new one. Other saved scenes
  keep the old order.
- FX returns cannot move: each one belongs to its effect slot.

## Safety net

`x32_undo` reverts any parameter change, including side effects such as an FX insert taken from another strip.
`x32_snapshot` / `x32_restore_snapshot` keep full copies of the desk on this computer. Overwriting or deleting snippets
and library presets cannot be undone.

## Not possible over the network

Firmware updates, and reading a stored scene without loading it.

## Development

`uv run pytest` runs against a simulated console; `uv run ruff check`. See `docs/CONTRACTS.md`. Protocol reference:
"Unofficial X32/M32 OSC Remote Protocol" by Patrick-Gilles Maillot.
