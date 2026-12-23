# Saymix @VERSION@: installation guide

Saymix lets an AI assistant (Claude, Codex, Cursor, Gemini CLI) look at and control a Behringer X32 over the network:
read channel names and levels, move channels, change sends, save scenes.

**Changes reach the PA immediately and are not confirmed.** Try it first with the system off or the main outputs muted.
Changes are logged and nearly all can be undone ("undo that").

## Before you start

- A computer on the **same network** as the console (cable or Wi-Fi on the same router).
- An AI app already installed: Claude Desktop, Claude Code, Codex, Cursor or Gemini CLI.
- Internet, once: the installer downloads Python and a few libraries.
- Know the console's IP address if you can (on the X32: Setup > Network). The installer can also find it.

## Install on a Mac

1. Quit the AI apps you want to connect, so they cannot overwrite the new settings. Unzip the download (double-click `saymix.zip`). Keep the folder `saymix` together.
2. Open **Terminal** (Cmd+Space, type "Terminal").
3. Type `bash ` (with a space after it), **drag the file `install-mac.sh` from the folder into the Terminal window**, press **Enter**.
   (Running it this way stops macOS from blocking a downloaded script.)
4. If it says it needs `uv` (a small free tool that installs Python programs), type `y` and Enter.
5. Pick your console from the list (or type its IP address) and choose the AI apps to connect (Enter = all found).
6. Open the AI app again.

## Install on Windows

1. Quit the AI apps you want to connect. Unzip the download (right-click `saymix.zip` > Extract All).
2. Right-click `install-windows.ps1` > **Run with PowerShell**.
3. If Windows blocks it, open PowerShell in that folder and run:
   `powershell -ExecutionPolicy Bypass -File install-windows.ps1`
4. Follow the same questions as on the Mac, then restart the AI app.

## First prompts

Open the AI app and say:

- "Give me an overview of my X32."
- "Which channels are muted?"
- "Take a snapshot of the desk before we start."
- "Move channel 12 to position 5." (Ask for a dry run first: "show me what would change".)
- "Build in-ears for Ana. She sings, on bus 3." After soundcheck: "Remember Ana's mix."
- "Undo the last change."

If a result mentions "problems", the console ignored part of the request. Tell the assistant to report them.

## Dangerous commands

Factory reset, formatting the SD card, deleting recordings and changing the console's IP are **switched off**.
The installer never turns them on.

## Update

Download the newer `saymix.zip`, unzip it and run the installer again. Your console and app settings are kept.

## Uninstall

1. Run the installer's setup with `--remove` to take the X32 out of your AI apps (backups are made):
   Mac: `~/.local/bin/saymix setup --remove` (or the path the installer printed).
   Windows: `saymix setup --remove` in PowerShell, using the full path printed by the installer if needed.
2. Then run `uv tool uninstall saymix` (if `uv` is not found, use `~/.local/bin/uv` on Mac or `%USERPROFILE%\.local\bin\uv.exe` on Windows).

Your change log and snapshots stay in the folder `.x32_mcp` in your user folder; delete it if you do not want them.

## Troubleshooting

- **"No console answered."** Check that the computer and the console are on the same network and that the console's
  network setting is not blocked by a firewall. Type the IP address by hand.
- **The AI app does not show the X32.** Quit it completely (Cmd+Q on Mac, close it in the system tray on Windows) and open it
  again. Run the installer again and check that your app is listed.
- **"SKIPPED ... cannot be read".** That app's settings file is damaged; the installer will not touch it. Fix or rename the
  file and run the installer again. The other apps are still set up.
- **"... is not on your PATH" warning.** You can ignore it; the apps are given the full path.
- **Offline errors.** Connect to the internet and run the installer again.
- **Backups.** Before changing a settings file the installer saves a copy beside it called `...x32-backup-<date>`.
- **Several apps at once.** That is fine: each app starts its own copy, and they take turns when writing to the console.

## Limits, said honestly

- Only **one X32 with firmware 4.06** has been checked on real hardware.
- The **Midas M32 has not been tested**.
- **On Windows** the installer and tests pass automatically, but nobody has used it with a real console yet.
- Only these were run on the real X32: reading, single changes, undo, saving scenes, renaming, bus sends and reordering.
  Everything else has only run against a simulator.
- It cannot update console firmware, and it cannot read a stored scene without loading it.
- Not affiliated with Behringer, Midas or any AI company. MIT licence, no warranty.
