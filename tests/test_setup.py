from __future__ import annotations

import json
import os
import stat
import sys
import tomllib
from pathlib import Path

import pytest
from simulator import Simulator

from x32_mcp import server, setup
from x32_mcp.setup import Refused, change_server, known_apps

CMD = "/opt/tools/x32-mcp"


def entry(host: str = "192.168.1.50", **extra: object) -> dict:
    return setup.build_entry({"env": extra} if extra else None, CMD, host, 10023, typed=False)


# ---- JSON files ---------------------------------------------------------------------------------

def test_creates_a_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    edit = change_server(path, "json", entry())
    assert edit.changed and edit.backup is None
    assert json.loads(path.read_text())["mcpServers"]["x32"] == {
        "command": CMD, "args": [], "env": {"X32_HOST": "192.168.1.50"}}


def test_keeps_everything_else_and_backs_up(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    original = {"theme": "dark", "projects": {"a": {"n": [1, 2]}}, "mcpServers": {"other": {"command": "x"}}}
    path.write_text(json.dumps(original))
    edit = change_server(path, "json", entry())
    data = json.loads(path.read_text())
    assert data["mcpServers"]["other"] == {"command": "x"} and data["theme"] == "dark"
    assert data["projects"] == original["projects"]
    assert edit.backup and json.loads(edit.backup.read_text()) == original


def test_keeps_extra_env_and_never_adds_destructive(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    old = {"mcpServers": {"x32": {"command": "uv", "args": ["run"], "env": {
        "X32_HOST": "192.168.1.20", "X32_ALLOW_DESTRUCTIVE": "1"}}}}
    path.write_text(json.dumps(old))
    change_server(path, "json", setup.build_entry(old["mcpServers"]["x32"], CMD, "192.168.1.50", 10023, False))
    env = json.loads(path.read_text())["mcpServers"]["x32"]["env"]
    assert env == {"X32_HOST": "192.168.1.50", "X32_ALLOW_DESTRUCTIVE": "1"}
    fresh = tmp_path / "f.json"
    change_server(fresh, "json", entry())
    assert "X32_ALLOW_DESTRUCTIVE" not in fresh.read_text()


def test_port_only_written_when_not_default() -> None:
    assert setup.build_entry(None, CMD, "h", 12345, False)["env"]["X32_PORT"] == "12345"
    assert "X32_PORT" not in setup.build_entry({"env": {"X32_PORT": "1"}}, CMD, "h", 10023, False)["env"]


def test_second_run_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    change_server(path, "json", entry())
    assert not change_server(path, "json", entry()).changed
    assert len(list(tmp_path.iterdir())) == 1  # no backup of an unchanged file


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", '{"mcpServers": 5}', '{"mcpServers": {"x32": 5}}'])
def test_broken_file_is_refused_and_untouched(tmp_path: Path, text: str) -> None:
    path = tmp_path / "c.json"
    path.write_text(text)
    with pytest.raises(Refused):
        change_server(path, "json", entry())
    assert path.read_text() == text and len(list(tmp_path.iterdir())) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need special rights on Windows")
def test_symlink_is_followed_and_kept(tmp_path: Path) -> None:
    real = tmp_path / "dotfiles" / "real.json"
    real.parent.mkdir()
    real.write_text('{"a": 1}')
    link = tmp_path / "settings.json"
    link.symlink_to(real)
    change_server(link, "json", entry())
    assert link.is_symlink() and "x32" in json.loads(real.read_text())["mcpServers"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no Unix permission bits")
def test_permissions_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    path.write_text("{}")
    path.chmod(0o600)
    change_server(path, "json", entry())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_remove(tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"mcpServers": {"x32": {"command": "x"}, "keep": {"command": "y"}}}))
    edit = change_server(path, "json", None)
    assert edit.changed and edit.backup
    assert json.loads(path.read_text()) == {"mcpServers": {"keep": {"command": "y"}}}
    assert not change_server(path, "json", None).changed


# ---- TOML ---------------------------------------------------------------------------------------

TOML = '''# my settings
model = "gpt"

[mcp_servers.other]
command = "node"   # keep me
args = ["a"]

[mcp_servers.x32]
command = "uv"
startup_timeout_sec = 30

[mcp_servers.x32.env]
X32_HOST = "192.168.1.20"
X32_ALLOW_DESTRUCTIVE = "1"

# about the next table
[tui]
theme = "dark"
'''


def test_toml_replaces_only_x32(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(TOML)
    before = tomllib.loads(TOML)
    old = before["mcp_servers"]["x32"]
    edit = change_server(path, "toml", setup.build_entry(old, CMD, "192.168.1.50", 10023, False))
    text = path.read_text()
    after = tomllib.loads(text)
    x32 = after["mcp_servers"].pop("x32")
    before["mcp_servers"].pop("x32")
    assert after == before
    assert x32["command"] == CMD and x32["startup_timeout_sec"] == 30
    assert x32["env"] == {"X32_HOST": "192.168.1.50", "X32_ALLOW_DESTRUCTIVE": "1"}
    assert "# keep me" in text and "# about the next table" in text and "# my settings" in text
    assert edit.backup and edit.backup.read_text() == TOML


def test_toml_new_and_remove(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    change_server(path, "toml", entry())
    assert tomllib.loads(path.read_text())["mcp_servers"]["x32"]["env"] == {"X32_HOST": "192.168.1.50"}
    change_server(path, "toml", None)
    assert tomllib.loads(path.read_text()) == {}


def test_toml_broken_or_odd_layout_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "b.toml"
    broken.write_text("this = = bad")
    with pytest.raises(Refused):
        change_server(broken, "toml", entry())
    assert broken.read_text() == "this = = bad"
    inline = tmp_path / "i.toml"
    inline.write_text('[mcp_servers]\nx32 = { command = "uv" }\n')
    with pytest.raises(Refused):  # the check after editing catches layouts it cannot rewrite safely
        change_server(inline, "toml", entry())
    assert inline.read_text() == '[mcp_servers]\nx32 = { command = "uv" }\n'


# ---- apps ---------------------------------------------------------------------------------------

def test_app_paths(tmp_path: Path) -> None:
    mac = {a.key: a.paths for a in known_apps(tmp_path, {}, "darwin")}
    assert mac["claude-desktop"] == (tmp_path / "Library/Application Support/Claude/claude_desktop_config.json",)
    assert mac["claude-code"] == (tmp_path / ".claude.json",)
    assert mac["codex"] == (tmp_path / ".codex/config.toml",)
    assert mac["cursor"] == (tmp_path / ".cursor/mcp.json",)
    assert mac["gemini"] == (tmp_path / ".gemini/settings.json",)
    store = tmp_path / "L/Packages/Claude_abc/LocalCache/Roaming/Claude"
    store.mkdir(parents=True)
    (store / "claude_desktop_config.json").write_text("{}")
    win = {a.key: a.paths for a in known_apps(tmp_path, {"APPDATA": str(tmp_path / "R"), "LOCALAPPDATA": str(tmp_path / "L")},
                                              "win32")}
    assert win["claude-desktop"] == (store / "claude_desktop_config.json", tmp_path / "R/Claude/claude_desktop_config.json")


def test_detect_needs_the_app_folder(tmp_path: Path) -> None:
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".codex").mkdir()
    keys = [a.key for a in setup.detect(known_apps(tmp_path, {}, "darwin")) if a.key != "claude-code"]
    assert keys == ["codex", "cursor"]


# ---- discovery against the local fake -----------------------------------------------------------

def test_discovery_finds_the_simulator(sim: Simulator) -> None:
    found = setup.discover(sim.port, lambda _: None, broadcast=["127.0.0.1"], scan=[])
    assert [(c.ip, c.name, c.model, c.firmware) for c in found] == [("127.0.0.1", "sim-x32", "X32", "4.06")]
    assert sim.writes == [] and sim.commands == []  # only /xinfo was sent


def test_discovery_falls_back_to_scan_and_survives_silence(sim: Simulator) -> None:
    lines: list[str] = []
    sim.silent = True
    assert setup.discover(sim.port, lines.append, broadcast=["127.0.0.1"], scan=["127.0.0.1"]) == []
    sim.silent = False
    assert len(setup.discover(sim.port, lines.append, broadcast=[], scan=["127.0.0.1"])) == 1


# ---- the whole dialogue -------------------------------------------------------------------------

def test_run_end_to_end_non_interactive(sim: Simulator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "settings.json").write_text("{broken")
    monkeypatch.setattr(setup, "server_command", lambda: CMD)
    lines: list[str] = []
    code = setup.run(["--yes", "--lang", "en", "--host", sim.host, "--port", str(sim.port), "--apps", "all"],
                     out=lines.append, home=tmp_path)
    text = "\n".join(lines)
    assert code == 1  # the broken Gemini file was skipped, the others went through
    assert "SKIPPED Gemini CLI" in text and "changes reach the PA immediately" in text
    assert (tmp_path / ".gemini" / "settings.json").read_text() == "{broken"
    cursor = json.loads((tmp_path / ".cursor/mcp.json").read_text())["mcpServers"]["x32"]
    assert cursor["command"] == CMD and cursor["env"]["X32_PORT"] == str(sim.port) and cursor["type"] == "stdio"
    assert tomllib.loads((tmp_path / ".codex/config.toml").read_text())["mcp_servers"]["x32"]["command"] == CMD

    setup.run(["--yes", "--lang", "es", "--remove", "--apps", "cursor,codex"], out=lines.append, home=tmp_path)
    assert "x32" not in json.loads((tmp_path / ".cursor/mcp.json").read_text())["mcpServers"]
    assert "uv tool uninstall x32-mcp" in lines[-1]


def test_run_interactive_unanswered_ip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".cursor").mkdir()
    monkeypatch.setattr(setup, "server_command", lambda: CMD)
    monkeypatch.setattr(setup, "ask_xinfo", lambda *a, **k: [])
    answers = iter(["", "192.168.1.50", "y"])  # apps: all, typed IP, continue anyway
    lines: list[str] = []
    assert setup.run(["--lang", "en"], ask=lambda _: next(answers), out=lines.append, home=tmp_path, found=[]) == 0
    assert any("did not answer" in line for line in lines)
    assert json.loads((tmp_path / ".cursor/mcp.json").read_text())["mcpServers"]["x32"]["env"]["X32_HOST"] == "192.168.1.50"


def test_language_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LC_ALL", "LC_MESSAGES", "LANGUAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    assert setup.detect_language() == "es"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert setup.detect_language() == "en"
    assert set(setup.MESSAGES["en"]) == set(setup.MESSAGES["es"])


# ---- dispatch and version -----------------------------------------------------------------------

def test_main_dispatch(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    started: list[str] = []

    class Fake:
        def run(self, transport: str) -> None:
            started.append(transport)

    monkeypatch.setattr(server, "build_server", lambda _console: Fake())
    monkeypatch.setattr(server.Console, "from_env", classmethod(lambda cls: object()))
    server.main([])
    assert started == ["stdio"]
    server.main(["--version"])
    assert capsys.readouterr().out.startswith("x32-mcp 1.")
    with pytest.raises(SystemExit) as exc:
        server.main(["setup", "--help"])
    assert exc.value.code == 0 and started == ["stdio"]


def test_version_matches_pyproject() -> None:
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert setup._version() == pyproject["project"]["version"] == "1.0.0"


def test_lock_works_across_handles(tmp_path: Path) -> None:
    from x32_mcp.osc import DeskLock

    lock = DeskLock(tmp_path / "desk.lock")
    with lock, lock:
        assert os.path.exists(tmp_path / "desk.lock")


def test_every_network_of_this_computer_is_searched():
    mac = "inet 127.0.0.1 netmask 0xff000000\ninet 10.2.0.7 netmask 0xffffff00 broadcast 10.2.0.255\ninet 192.168.1.9"
    windows = "IPv4 Address. . : 172.20.3.4\n Subnet Mask . . : 255.255.255.0\n Default Gateway . : 172.20.3.1"
    assert setup.local_prefixes(mac) == ["10.2.0", "192.168.1"]
    assert setup.local_prefixes(windows) == ["172.20.3"]
