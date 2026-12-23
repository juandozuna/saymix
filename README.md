# Saymix: an X32 MCP server to control a Behringer X32 with AI

[![Eight channel strips and the sentence "Move Vox 1 to channel 1"](docs/og.png)](https://juandozuna.github.io/saymix/)

A free MCP server that lets AI apps (Claude, Codex, Cursor, Gemini CLI) control a Behringer X32 digital mixer over the
network in plain words: reorder channels without re-plugging, mix, patch, manage scenes, and reach every other
parameter (OSC, UDP 10023).

**[Website and install guide](https://juandozuna.github.io/saymix/)** ·
**[Sitio y guía en español](https://juandozuna.github.io/saymix/es/)** ·
**[Download](https://github.com/juandozuna/saymix/releases/latest/download/saymix.zip)**

Status: checked on an X32 with firmware 4.06: reading, single writes, undo, scene saving, renaming, bus sends and
reordering (a full 32-channel move kept every source and send). The remaining tools have only run against the simulator,
and no M32 has been tested; try them first when nothing is live.

**Changes reach the PA immediately. There are no confirmations.** Changes are verified and logged, and nearly all can be undone.

## Install (for sound engineers)

1. Quit the AI apps you want to connect. Download **[saymix.zip](https://github.com/juandozuna/saymix/releases/latest/download/saymix.zip)** and unzip it.
2. Mac: open Terminal, type `bash ` (with a space), drag `install-mac.sh` into the window, press Enter.
   Windows: right-click `install-windows.ps1` > Run with PowerShell.
3. Pick your console and your AI apps (Claude Desktop, Claude Code, Codex, Cursor, Gemini CLI), open the app and say
   "Give me an overview of my X32".

The zip contains step-by-step guides in English (`INSTALL.md`) and Spanish (`INSTALL.es.md`). Website:
https://juandozuna.github.io/saymix/

On Windows the installer and tests pass automatically on GitHub, but nobody has used it with a real console yet. The Midas
M32 has not been tested. To connect or disconnect later:
`saymix setup` and `saymix setup --remove` (options: `--host`, `--apps`, `--yes`, `--lang en|es`).

## For developers

The website is built from `site/` with `uv run python site/build.py` (writes `docs/index.html`).
Build the download with `bash scripts/build_bundle.sh` (writes `dist/saymix.zip` and `dist/SHA256SUMS.txt`).

## Run

```sh
X32_HOST=192.168.1.50 uv run saymix
```

| Variable | Meaning |
|---|---|
| `X32_HOST` | IP address of the console (required) |
| `X32_PORT` | UDP port, default 10023 |
| `X32_DATA_DIR` | Change log and snapshots, default `~/.x32_mcp` |
| `X32_ALLOW_DESTRUCTIVE` | `1` allows factory reset, SD card format, deleting recordings and markers, and IP changes |

Example client entry (Claude, Cursor, Gemini):

```json
{"mcpServers": {"x32": {"command": "uv", "args": ["run", "--directory", "/path/to/x32_mcp", "saymix"],
                        "env": {"X32_HOST": "192.168.1.50"}}}}
```

## In-ear mixes that remember the band

- `x32_in_ears` builds a monitor mix for a guitarist, singer, drummer, bassist, keys player or speaker. It recognises
  channels by name (English and Spanish), works from your main mix, and only touches that player's bus.
- `x32_remember_musician` saves what the player ended up with. Next time `x32_in_ears` brings it back by instrument and
  name, on any channel order and any bus. `x32_musicians` lists or forgets them. The file stays on your computer.
- The starting levels are in `src/x32_mcp/band.py`. The guitarist's was set up on a real desk, the others are untested.
- Parked channels, channels without an input, talkback and crowd mics are left alone and reported.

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
