"""`x32-mcp setup`: find the console and connect it to the AI apps installed on this computer.

Plain standard library on purpose. The only thing sent to the network is /xinfo, which just asks a console who it is.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import locale
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .osc import PORT, decode, encode

SERVER = "x32"

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "title": "X32 MCP setup",
        "looking": "Looking for X32 / M32 consoles on this network...",
        "scanning": "No answer yet. Trying every address on {net}.x ...",
        "found": "Consoles found:",
        "none": "No console answered.",
        "pick": "Number of your console, or type its IP address [{default}]: ",
        "type_ip": "Type the console's IP address (on the console: Setup > Network): ",
        "no_answer": "{host} did not answer. Check the address and that this computer is on the same network.",
        "use_anyway": "Use it anyway? [y/N] ",
        "answers": "{host} answered: {name} ({model}, firmware {fw})",
        "apps_found": "AI apps found on this computer:",
        "no_apps": "No supported AI app was found. Install one and run this again.",
        "which_apps": "Connect which? Numbers separated by commas, Enter for all [{default}]: ",
        "backup": "backup: {path}",
        "ok": "connected: {app} ({path})",
        "removed": "removed: {app} ({path})",
        "nothing": "nothing to remove: {app}",
        "same": "already set up: {app}",
        "skipped": "SKIPPED {app}: {path} cannot be read ({why}). Fix or delete that file, then run setup again.",
        "mismatch": "SKIPPED {app}: the file {path} has a layout this tool does not dare to change.",
        "warn": "WARNING: changes reach the PA immediately and are not confirmed. Try it with the system off first.",
        "destructive": "Dangerous commands (factory reset, format, IP change) stay OFF.",
        "next": "Next: quit the app completely, open it again and say: \"Give me an overview of my X32\".",
        "uninstall": "To uninstall completely, run:  uv tool uninstall x32-mcp",
        "need_host": "No console chosen. Use --host 192.168.1.50",
        "many": "More than one console answered; choose one with --host.",
        "bad_apps": "Unknown app name: {name}. Choose from: {names}",
        "nothing_done": "Nothing was changed.",
    },
    "es": {
        "title": "Configuracion de X32 MCP",
        "looking": "Buscando consolas X32 / M32 en esta red...",
        "scanning": "Sin respuesta todavia. Probando todas las direcciones de {net}.x ...",
        "found": "Consolas encontradas:",
        "none": "Ninguna consola respondio.",
        "pick": "Numero de tu consola, o escribe su direccion IP [{default}]: ",
        "type_ip": "Escribe la direccion IP de la consola (en la consola: Setup > Network): ",
        "no_answer": "{host} no respondio. Revisa la direccion y que esta computadora este en la misma red.",
        "use_anyway": "Usarla de todos modos? [s/N] ",
        "answers": "{host} respondio: {name} ({model}, firmware {fw})",
        "apps_found": "Aplicaciones de IA encontradas en esta computadora:",
        "no_apps": "No se encontro ninguna aplicacion de IA compatible. Instala una y vuelve a ejecutar esto.",
        "which_apps": "Cuales conectar? Numeros separados por comas, Enter para todas [{default}]: ",
        "backup": "copia de seguridad: {path}",
        "ok": "conectado: {app} ({path})",
        "removed": "quitado: {app} ({path})",
        "nothing": "nada que quitar: {app}",
        "same": "ya estaba configurado: {app}",
        "skipped": "OMITIDO {app}: no se puede leer {path} ({why}). Arregla o borra ese archivo y ejecuta de nuevo.",
        "mismatch": "OMITIDO {app}: el archivo {path} tiene una estructura que esta herramienta no se atreve a cambiar.",
        "warn": "AVISO: los cambios llegan al PA al instante y no se confirman. Pruebalo antes con el sistema apagado.",
        "destructive": "Los comandos peligrosos (reset de fabrica, formatear, cambiar IP) siguen DESACTIVADOS.",
        "next": "Ahora: cierra la aplicacion del todo, abrela de nuevo y di: \"Dame un resumen de mi X32\".",
        "uninstall": "Para desinstalar del todo, ejecuta:  uv tool uninstall x32-mcp",
        "need_host": "No se eligio ninguna consola. Usa --host 192.168.1.50",
        "many": "Respondio mas de una consola; elige una con --host.",
        "bad_apps": "Aplicacion desconocida: {name}. Elige entre: {names}",
        "nothing_done": "No se cambio nada.",
    },
}


def detect_language() -> str:
    """'es' when the system language is Spanish, otherwise 'en'."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        if value := os.environ.get(name):
            return "es" if value.lower().startswith("es") else "en"
    if sys.platform == "win32":
        import ctypes

        return "es" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0A else "en"
    code = locale.getlocale()[0] or ""
    return "es" if code.lower().startswith("es") else "en"


# ---- finding consoles --------------------------------------------------------------------------

@dataclass(frozen=True)
class Console:
    ip: str
    name: str
    model: str
    firmware: str


def _parse_xinfo(data: bytes, sender: str) -> Console | None:
    try:
        address, args = decode(data)
    except (ValueError, IndexError):
        return None
    if address != "/xinfo" or len(args) < 4:
        return None
    return Console(sender, str(args[1]), str(args[2]), str(args[3]))


def ask_xinfo(targets: Iterable[str], port: int = PORT, wait: float = 1.0) -> list[Console]:
    """Send /xinfo (read-only) to each address and collect who answers within `wait` seconds."""
    found: dict[str, Console] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        packet = encode("/xinfo")
        for target in targets:
            with contextlib.suppress(OSError):
                sock.sendto(packet, (target, port))
        deadline = time.monotonic() + wait
        while (left := deadline - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data, (sender, _) = sock.recvfrom(4096)
            except TimeoutError:
                break
            except OSError:  # Windows reports an unreachable address here; keep listening
                continue
            if console := _parse_xinfo(data, sender):
                found[sender] = console
    finally:
        sock.close()
    return list(found.values())


def local_prefixes(listing: str | None = None) -> list[str]:
    """First three numbers of every private network this computer is on, like '192.168.1'. Sends nothing.

    Often there are two: the console on a cable and the internet on Wi-Fi.
    """
    for command in (["ipconfig"],) if sys.platform == "win32" else (["ifconfig"], ["ip", "-4", "addr"]):
        if listing is None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                listing = subprocess.run(command, check=False, capture_output=True, text=True,
                                         errors="replace", timeout=5).stdout
    private = r"\b(10\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+|192\.168\.\d+)\.\d+\b"
    return list(dict.fromkeys(re.findall(private, listing or "")))


def discover(port: int = PORT, out: Callable[[str], None] = print, msg: dict[str, str] | None = None,
             broadcast: Iterable[str] | None = None, scan: Iterable[str] | None = None) -> list[Console]:
    """Broadcast first; when nothing answers, ask every address of the local networks one by one."""
    msg = msg or MESSAGES["en"]
    prefixes = local_prefixes() if broadcast is None or scan is None else []
    if broadcast is None:
        broadcast = ["255.255.255.255", *(f"{prefix}.255" for prefix in prefixes)]
    found = ask_xinfo(broadcast, port)
    if not found:
        if scan is None:
            scan = [f"{prefix}.{i}" for prefix in prefixes for i in range(1, 255)]
        if scan:
            out(msg["scanning"].format(net=".x, ".join(prefixes)))
            found = ask_xinfo(scan, port, wait=2.0)
    return found


# ---- the apps ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class App:
    key: str
    name: str
    paths: tuple[Path, ...]  # candidate config files
    kind: str  # json or toml
    typed: bool = False  # entry carries "type": "stdio"

    def existing(self) -> list[Path]:
        """Config files to change: the ones that exist, or a missing one whose folder exists."""
        have = [p for p in self.paths if p.exists()]
        return have or [p for p in self.paths[:1] if p.parent.exists()]


def known_apps(home: Path, env: dict[str, str] | None = None, platform: str | None = None) -> list[App]:
    env, platform = os.environ if env is None else env, platform or sys.platform
    if platform == "win32":
        appdata = Path(env.get("APPDATA") or home / "AppData" / "Roaming")
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        # The Microsoft Store build keeps its own copy of the roaming folder inside its package folder.
        store = tuple(sorted((local / "Packages").glob("Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"))
                      if (local / "Packages").is_dir() else ())
        desktop = (*store, appdata / "Claude" / "claude_desktop_config.json")
    else:
        desktop = (home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",)
    return [
        App("claude-desktop", "Claude Desktop", desktop, "json"),
        App("claude-code", "Claude Code", (home / ".claude.json",), "json", typed=True),
        App("codex", "Codex", (home / ".codex" / "config.toml",), "toml"),
        App("cursor", "Cursor", (home / ".cursor" / "mcp.json",), "json", typed=True),
        App("gemini", "Gemini CLI", (home / ".gemini" / "settings.json",), "json"),
    ]


def detect(apps: list[App]) -> list[App]:
    found = []
    for app in apps:
        if app.existing() or (app.key == "claude-code" and shutil.which("claude")):
            found.append(app)
    return found


# ---- changing config files ---------------------------------------------------------------------

class Refused(Exception):
    """A file this tool will not change. The text says why."""


@dataclass
class Edit:
    path: Path
    changed: bool
    backup: Path | None = None


def server_command() -> str:
    """Absolute path of the installed x32-mcp program. Desktop apps do not see the shell PATH."""
    for candidate in (Path(sys.argv[0]), Path(sys.argv[0] + ".exe")):
        if candidate.stem == "x32-mcp" and candidate.is_file():
            return str(candidate.absolute())
    sibling = Path(sys.executable).parent / ("x32-mcp.exe" if sys.platform == "win32" else "x32-mcp")
    if sibling.is_file():
        return str(sibling)
    return shutil.which("x32-mcp") or "x32-mcp"


def build_entry(old: dict[str, Any] | None, command: str, host: str, port: int, typed: bool) -> dict[str, Any]:
    """The x32 entry: keeps whatever else the old one had (for example X32_ALLOW_DESTRUCTIVE)."""
    entry = dict(old or {})
    env = {k: v for k, v in dict(entry.get("env") or {}).items() if k not in ("X32_HOST", "X32_PORT")}
    env["X32_HOST"] = host
    if port != PORT:
        env["X32_PORT"] = str(port)
    entry.update(command=command, args=[], env=env)
    if typed:
        entry["type"] = "stdio"
    return entry


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise Refused(f"cannot write {type(value).__name__}")


def _toml_block(entry: dict[str, Any]) -> str:
    lines = [f"[mcp_servers.{SERVER}]"]
    lines += [f"{k} = {_toml_value(v)}" for k, v in entry.items() if k != "env"]
    if entry.get("env"):
        lines += ["", f"[mcp_servers.{SERVER}.env]"]
        lines += [f"{json.dumps(k)} = {_toml_value(v)}" for k, v in entry["env"].items()]
    return "\n".join(lines) + "\n"


def _is_server_header(line: str) -> bool:
    compact = line.strip().replace(" ", "").replace('"', "")
    return compact.startswith((f"[mcp_servers.{SERVER}]", f"[mcp_servers.{SERVER}."))


def _toml_without_server(text: str) -> str:
    """The text with the x32 tables cut out. Comments and blank lines above the next table stay."""
    kept: list[str] = []
    pending: list[str] = []  # comments and blank lines inside a cut table: they may belong to the next one
    skipping = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = _is_server_header(line)
            if not skipping:
                kept += pending
            pending = []
        if not skipping:
            kept.append(line)
        elif stripped == "" or stripped.startswith("#"):
            pending.append(line)
        else:
            pending = []
    return "".join(kept)


def _read(path: Path, kind: str) -> tuple[str, dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text) if kind == "toml" else (json.loads(text) if text.strip() else {})
    except (OSError, ValueError) as exc:  # json and toml errors are both ValueError
        raise Refused(str(exc)) from exc
    if not isinstance(data, dict):
        raise Refused("the file is not an object")
    return text, data


def _write_atomic(real: Path, text: str) -> None:
    """Write beside the file and swap it in, keeping its permissions."""
    handle, temp_name = tempfile.mkstemp(prefix=real.name + ".", suffix=".tmp", dir=real.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if real.exists():
            shutil.copymode(real, temp)
        os.replace(temp, real)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def change_server(path: Path, kind: str, entry: dict[str, Any] | None) -> Edit:
    """Set (entry given) or remove (entry None) the x32 server in one config file.

    Follows symlinks, backs the file up first, and checks that nothing but the x32 entry differs afterwards.
    Raises Refused, leaving the file untouched, when the file does not parse or the result is not as expected.
    """
    real = Path(os.path.realpath(path))
    exists = real.exists()
    text, data = _read(real, kind) if exists else ("", {})
    table_key = "mcp_servers" if kind == "toml" else "mcpServers"
    servers = data.get(table_key, {})
    if not isinstance(servers, dict):
        raise Refused(f"'{table_key}' is not a table")
    old = servers.get(SERVER)
    if old is not None and not isinstance(old, dict):
        raise Refused(f"'{SERVER}' is not a table")
    if entry is None and old is None:
        return Edit(real, False)

    expected = json.loads(json.dumps(data))
    if entry is None:
        expected[table_key].pop(SERVER)
    else:
        expected.setdefault(table_key, {})[SERVER] = entry
    if expected == data:
        return Edit(real, False)

    if kind == "toml":
        new_text = _toml_without_server(text)
        if entry is not None:
            new_text = new_text.rstrip("\n") + ("\n\n" if new_text.strip() else "") + _toml_block(entry)
        check = tomllib.loads
    else:
        new_text = json.dumps(expected, indent=2, ensure_ascii=False) + ("\n" if text.endswith("\n") or not exists else "")
        check = json.loads
    try:
        result = check(new_text)
    except ValueError as exc:
        raise Refused(f"the result would not parse ({exc})") from exc
    if kind == "toml" and expected.get(table_key) == {}:  # an empty table has no text form
        expected.pop(table_key)
    if result != expected:
        raise Refused("the result is not what was intended")

    backup = None
    if exists:
        backup = real.with_name(f"{real.name}.x32-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(real, backup)
    _write_atomic(real, new_text)
    return Edit(real, True, backup)


def connect(app: App, command: str, host: str, port: int) -> list[Edit]:
    edits = []
    for path in app.existing():
        _, data = _read(path, app.kind) if path.exists() else ("", {})
        old = data.get("mcp_servers" if app.kind == "toml" else "mcpServers", {})
        old = old.get(SERVER) if isinstance(old, dict) else None
        entry = build_entry(old if isinstance(old, dict) else None, command, host, port, app.typed)
        edits.append(change_server(path, app.kind, entry))
    return edits


def disconnect(app: App) -> list[Edit]:
    return [change_server(path, app.kind, None) for path in app.paths if path.exists()]


# ---- the dialogue ------------------------------------------------------------------------------

def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("x32-mcp")
    except PackageNotFoundError:
        return "unknown"


def _choose_console(args: argparse.Namespace, ask: Callable[[str], str], out: Callable[[str], None],
                    msg: dict[str, str], found: list[Console] | None = None) -> str | None:
    """The console IP to use, or None for 'none chosen'."""
    if args.host:
        host = args.host
    else:
        out(msg["looking"])
        found = discover(args.port, out, msg) if found is None else found
        if args.yes:
            if len(found) != 1:
                out(msg["many"] if found else msg["none"])
                return None
            return found[0].ip
        if found:
            out(msg["found"])
            for i, c in enumerate(found, 1):
                out(f"  {i}. {c.name}  {c.model}  {c.ip}  firmware {c.firmware}")
        else:
            out(msg["none"])
        answer = ask(msg["pick"].format(default="1") if found else msg["type_ip"]).strip()
        if found and (answer == "" or answer.isdigit()):
            index = int(answer or 1) - 1
            return found[index].ip if 0 <= index < len(found) else None
        host = answer
        if not host:
            return None
    reply = ask_xinfo([host], args.port, wait=2.0)
    if reply:
        out(msg["answers"].format(host=host, name=reply[0].name, model=reply[0].model, fw=reply[0].firmware))
    else:
        out(msg["no_answer"].format(host=host))
        if not args.yes and not ask(msg["use_anyway"]).strip().lower().startswith(("y", "s")):
            return None
    return host


def _choose_apps(args: argparse.Namespace, ask: Callable[[str], str], out: Callable[[str], None],
                 msg: dict[str, str], apps: list[App], detected: list[App]) -> list[App] | None:
    if args.apps:
        wanted = [a.strip().lower() for a in args.apps.split(",") if a.strip()]
        if "all" in wanted:
            return detected
        by_key = {a.key: a for a in apps}
        for name in wanted:
            if name not in by_key:
                out(msg["bad_apps"].format(name=name, names=", ".join(by_key)))
                return None
        return [by_key[n] for n in wanted]
    if not detected:
        out(msg["no_apps"])
        return []
    out(msg["apps_found"])
    for i, app in enumerate(detected, 1):
        out(f"  {i}. {app.name}")
    if args.yes:
        return detected
    answer = ask(msg["which_apps"].format(default=",".join(str(i) for i in range(1, len(detected) + 1)))).strip()
    if not answer:
        return detected
    picks = [int(x) for x in answer.replace(" ", "").split(",") if x.isdigit()]
    return [detected[i - 1] for i in picks if 1 <= i <= len(detected)]


def run(argv: list[str], ask: Callable[[str], str] = input, out: Callable[[str], None] = print,
        home: Path | None = None, found: list[Console] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="x32-mcp setup", description="Connect your X32 to your AI apps.")
    parser.add_argument("--host", help="IP address of the console, e.g. 192.168.1.50")
    parser.add_argument("--port", type=int, default=PORT, help=argparse.SUPPRESS)
    parser.add_argument("--apps", help="claude-desktop,claude-code,codex,cursor,gemini or all")
    parser.add_argument("--yes", action="store_true", help="do not ask questions")
    parser.add_argument("--lang", choices=["en", "es"], help="language of the messages")
    parser.add_argument("--remove", action="store_true", help="take the X32 out of the AI apps")
    parser.add_argument("--version", action="version", version=f"x32-mcp {_version()}")
    args = parser.parse_args(argv)
    msg = MESSAGES[args.lang or detect_language()]
    apps = known_apps(home or Path.home())

    out(msg["title"])
    chosen_apps = _choose_apps(args, ask, out, msg, apps, detect(apps) if not args.remove else apps)
    if not chosen_apps:
        out(msg["nothing_done"])
        return 1 if chosen_apps is None else 0
    host = None
    if not args.remove:
        host = _choose_console(args, ask, out, msg, found)
        if host is None:
            out(msg["need_host"])
            out(msg["nothing_done"])
            return 1
    command = server_command()
    failed = False
    for app in chosen_apps:
        try:
            edits = disconnect(app) if args.remove else connect(app, command, host or "", args.port)
        except Refused as exc:
            failed = True
            path = next(iter(app.existing() or app.paths))
            out(msg["skipped"].format(app=app.name, path=path, why=exc))
            continue
        if not edits or not any(e.changed for e in edits):
            out(msg["nothing" if args.remove else "same"].format(app=app.name))
        for edit in edits:
            if edit.backup:
                out("  " + msg["backup"].format(path=edit.backup))
            if edit.changed:
                out(msg["removed" if args.remove else "ok"].format(app=app.name, path=edit.path))
    out("")
    if args.remove:
        out(msg["uninstall"])
        return 1 if failed else 0
    out(msg["warn"])
    out(msg["destructive"])
    out(msg["next"])
    return 1 if failed else 0
