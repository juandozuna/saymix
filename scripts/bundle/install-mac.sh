#!/bin/bash
# X32 MCP installer for macOS. Run it with:  bash install-mac.sh
# Installs uv (only if missing and you agree), installs x32-mcp from this folder, then connects your AI apps.
# Extra options are passed on to "x32-mcp setup", for example:  bash install-mac.sh --host 192.168.1.50
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"

# Spanish when the Mac is set to Spanish, English otherwise.
LANG_CODE=en
case "${X32_LANG:-$(defaults read -g AppleLanguages 2>/dev/null | sed -n 2p | tr -d ' "')}" in
  es*) LANG_CODE=es ;;
esac
say() { if [ "$LANG_CODE" = es ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi; }
die() { echo; say "ERROR: $1" "ERROR: $2"; exit 1; }

say "== X32 MCP installer ==" "== Instalador de X32 MCP =="

# 1. uv, the tool that installs Python programs
find_uv() {
  if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
  for p in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [ -x "$p" ]; then echo "$p"; return 0; fi
  done
  return 1
}

UV="$(find_uv || true)"
if [ -z "$UV" ]; then
  echo
  say "This needs 'uv' (a small free tool from astral.sh that installs Python programs). It is not on this Mac." \
      "Esto necesita 'uv' (una herramienta pequena y gratuita de astral.sh que instala programas de Python). No esta en este Mac."
  say "It will be downloaded with uv's official installer into ~/.local/bin. Your shell settings are not changed." \
      "Se descargara con el instalador oficial de uv en ~/.local/bin. No se cambia la configuracion de tu terminal."
  if [ "${X32_YES:-}" = 1 ]; then
    answer=y
  else
    if [ "$LANG_CODE" = es ]; then printf 'Instalar uv ahora? [s/N] '; else printf 'Install uv now? [y/N] '; fi
    read -r answer || answer=n
  fi
  case "$answer" in
    y|Y|s|S|si|SI|yes) ;;
    *) die "uv was not installed, so nothing was done." "uv no se instalo, asi que no se hizo nada." ;;
  esac
  command -v curl >/dev/null 2>&1 || die "curl is missing." "Falta curl."
  UV_SCRIPT="$(mktemp "${TMPDIR:-/tmp}/uv-install.XXXXXX")"
  if ! curl -LsSf https://astral.sh/uv/install.sh -o "$UV_SCRIPT" \
     || ! UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh "$UV_SCRIPT"; then
    rm -f "$UV_SCRIPT"
    die "Could not download uv. Check your internet connection and run this again." \
        "No se pudo descargar uv. Revisa tu conexion a internet y ejecuta esto de nuevo."
  fi
  UV="$(find_uv || true)"
  [ -n "$UV" ] || die "uv was installed but cannot be found." "uv se instalo pero no se encuentra."
fi

# 2. x32-mcp itself, with the exact library versions that were tested
WHEEL=""
for f in "$HERE"/x32_mcp-*.whl; do [ -f "$f" ] && WHEEL="$f"; done
[ -n "$WHEEL" ] || die "The x32_mcp .whl file is not next to this script. Unzip the whole download first." \
                       "No encuentro el archivo .whl junto a este script. Descomprime primero toda la descarga."
echo
say "Installing x32-mcp..." "Instalando x32-mcp..."
# uv reads a space in a path as the end of a package name, so go into the folder and use plain relative names.
cd "$HERE"
if ! "$UV" tool install --force --constraints constraints.txt "./$(basename "$WHEEL")"; then
  die "The install failed. If you are offline, connect to the internet (it downloads Python and libraries once) and run this again." \
      "La instalacion fallo. Si no tienes internet, conectate (descarga Python y bibliotecas una vez) y ejecuta esto de nuevo."
fi

BIN="$("$UV" tool dir --bin)"
EXE="$BIN/x32-mcp"
[ -x "$EXE" ] || die "x32-mcp was installed but not found at $EXE" "x32-mcp se instalo pero no esta en $EXE"

# 3. find the console and connect the AI apps
echo
"$EXE" setup --lang "$LANG_CODE" "$@"
