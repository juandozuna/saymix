"""Builds dist/saymix.mcpb, the one-click bundle for Claude Desktop, and dist/server.json for the MCP Registry.

Run after scripts/build_bundle.sh:  uv run python scripts/build_mcpb.py
"""

import hashlib
import json
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
REPO = "https://github.com/juandozuna/saymix"
SITE = "https://juandozuna.github.io/saymix/"
MANIFEST = {
    "manifest_version": "0.4", "name": "saymix", "display_name": "Saymix for Behringer X32", "version": VERSION,
    "description": "Control a Behringer X32 mixer in plain words: reorder channels, build in-ear mixes, save scenes.",
    "author": {"name": "Juan Ozuna", "url": "https://github.com/juandozuna"},
    "repository": {"type": "git", "url": REPO}, "homepage": SITE, "license": "MIT",
    "keywords": ["x32", "behringer", "mixer", "live sound", "osc"],
    "server": {"type": "uv", "entry_point": "src/x32_mcp/server.py", "mcp_config": {
        "command": "uv", "args": ["run", "--no-dev", "--frozen", "--directory", "${__dirname}", "saymix"],
        "env": {"X32_HOST": "${user_config.x32_host}"}}},
    "user_config": {"x32_host": {"type": "string", "title": "Console IP address", "required": True,
                                 "description": "On the console: Setup > Network. For example 192.168.1.50"}},
    "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"python": ">=3.11"}},
}
SERVER = {
    "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
    "name": "io.github.juandozuna/saymix", "title": "Saymix for Behringer X32",
    "description": "Control a Behringer X32 mixer: reorder channels, in-ear mixes that remember players, undo.",
    "version": VERSION, "websiteUrl": SITE, "repository": {"url": REPO, "source": "github"},
}

out = ROOT / "dist" / "saymix.mcpb"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("manifest.json", json.dumps(MANIFEST, indent=2))
    for file in ["pyproject.toml", "uv.lock", "README.md", "LICENSE", *sorted((ROOT / "src").rglob("*.py"))]:
        z.write(ROOT / file, Path(ROOT / file).relative_to(ROOT))
digest = hashlib.sha256(out.read_bytes()).hexdigest()
SERVER["packages"] = [{"registryType": "mcpb", "identifier": f"{REPO}/releases/download/v{VERSION}/saymix.mcpb",
                       "fileSha256": digest, "transport": {"type": "stdio"}}]
(ROOT / "dist" / "server.json").write_text(json.dumps(SERVER, indent=2) + "\n")
with (ROOT / "dist" / "SHA256SUMS.txt").open("a") as sums:
    sums.write(f"{digest}  saymix.mcpb\n")
print(f"Built {out.name} and server.json, version {VERSION}")
