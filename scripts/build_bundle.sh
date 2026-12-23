#!/bin/bash
# Builds dist/x32-mcp.zip (the download for sound engineers) and dist/SHA256SUMS.txt.
# Run from anywhere:  bash scripts/build_bundle.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(uv run --quiet python -c 'import tomllib;print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"

rm -rf dist
mkdir -p dist/stage/x32-mcp
uv build --wheel --out-dir dist/stage/x32-mcp
uv export --frozen --no-dev --no-hashes --no-emit-project --no-header -o dist/stage/x32-mcp/constraints.txt
cp scripts/bundle/install-mac.sh scripts/bundle/install-windows.ps1 LICENSE dist/stage/x32-mcp/
cp scripts/bundle/INSTALL.md scripts/bundle/INSTALL.es.md dist/stage/x32-mcp/
# The guides name the version they belong to.
sed -i.bak "s/@VERSION@/$VERSION/g" dist/stage/x32-mcp/INSTALL.md dist/stage/x32-mcp/INSTALL.es.md
rm -f dist/stage/x32-mcp/*.bak dist/stage/x32-mcp/.gitignore
chmod 644 dist/stage/x32-mcp/*
(cd dist/stage && zip -q -r -X ../x32-mcp.zip x32-mcp)
rm -rf dist/stage
(cd dist && shasum -a 256 x32-mcp.zip > SHA256SUMS.txt)
echo "Built dist/x32-mcp.zip (version $VERSION)"
cat dist/SHA256SUMS.txt
