#!/bin/bash
# Builds dist/saymix.zip (the download for sound engineers) and dist/SHA256SUMS.txt.
# Run from anywhere:  bash scripts/build_bundle.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(uv run --quiet python -c 'import tomllib;print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')"

rm -rf dist
mkdir -p dist/stage/saymix
uv build --wheel --out-dir dist/stage/saymix
uv export --frozen --no-dev --no-hashes --no-emit-project --no-header -o dist/stage/saymix/constraints.txt
cp scripts/bundle/install-mac.sh scripts/bundle/install-windows.ps1 LICENSE dist/stage/saymix/
cp scripts/bundle/INSTALL.md scripts/bundle/INSTALL.es.md dist/stage/saymix/
# The guides name the version they belong to.
sed -i.bak "s/@VERSION@/$VERSION/g" dist/stage/saymix/INSTALL.md dist/stage/saymix/INSTALL.es.md
rm -f dist/stage/saymix/*.bak dist/stage/saymix/.gitignore
chmod 644 dist/stage/saymix/*
(cd dist/stage && zip -q -r -X ../saymix.zip saymix)
rm -rf dist/stage
(cd dist && shasum -a 256 saymix.zip > SHA256SUMS.txt)
echo "Built dist/saymix.zip (version $VERSION)"
cat dist/SHA256SUMS.txt
