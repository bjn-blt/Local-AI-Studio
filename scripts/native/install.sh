#!/bin/sh
# Native preview bootstrap: pinned uv archive, no sudo/profile/PATH changes.
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SOURCE=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
case "$(uname -s):$(uname -m)" in
  Darwin:arm64|Darwin:aarch64)
    TARGET=macos-arm64; ARCHIVE=uv-aarch64-apple-darwin.tar.gz
    SHA=bf1e4fb6f5f5079a2902ad3f3a9e2d337575b226a1378f2449d8404353650608
    MEMBER=uv-aarch64-apple-darwin/uv ;;
  Darwin:x86_64)
    TARGET=macos-x86_64; ARCHIVE=uv-x86_64-apple-darwin.tar.gz
    SHA=5c35634957db7ebd9c2e4cc6c66b8979fb2c26a6b0dbd1d214d6acbac4033a89
    MEMBER=uv-x86_64-apple-darwin/uv ;;
  Linux:x86_64)
    TARGET=linux-x86_64; ARCHIVE=uv-x86_64-unknown-linux-gnu.tar.gz
    SHA=e4f169ec380f1793b898a6f1fcbacd22db25cf7ca0349a6e96ffb85b69998d04
    MEMBER=uv-x86_64-unknown-linux-gnu/uv ;;
  Linux:aarch64|Linux:arm64)
    TARGET=linux-arm64; ARCHIVE=uv-aarch64-unknown-linux-gnu.tar.gz
    SHA=611ff684f193a84d2fdad29c5f12505d02ece94984c7c982cdde950eba5c95b9
    MEMBER=uv-aarch64-unknown-linux-gnu/uv ;;
  *) printf '%s\n' 'Unsupported platform. See docs/native-installation.md.' >&2; exit 1 ;;
esac
ACCEPT=no
for arg in "$@"; do [ "$arg" != '--accept' ] || ACCEPT=yes; done
if [ "$ACCEPT" != yes ]; then
  printf '%s\n' 'Local AI Studio installs into your private application-data folder.' \
    'It downloads pinned Python 3.12.15 and core dependencies; models are separate.' \
    'No administrator access, login item or shell-profile change. Read docs/native-installation.md.' \
    'Type INSTALL to continue (or pass --accept for a scripted installation):'
  read -r answer
  [ "$answer" = INSTALL ] || exit 0
fi
command -v curl >/dev/null 2>&1 || { printf '%s\n' 'curl is required for the installer.' >&2; exit 1; }
TEMP_BASE=${TMPDIR:-/tmp}
WORK=$(mktemp -d "$TEMP_BASE/local-ai-studio-bootstrap.XXXXXXXX")
trap 'rm -f "$WORK/archive.tar.gz" "$WORK/uv"; rmdir "$WORK" 2>/dev/null || true' EXIT HUP INT TERM
if [ -f "$SOURCE/native-tools/$ARCHIVE" ]; then
  cp "$SOURCE/native-tools/$ARCHIVE" "$WORK/archive.tar.gz"
else
  printf 'Downloading verified uv 0.13.3 for %s (about 14–17 MB).\n' "$TARGET"
  curl --fail --location --proto '=https' --proto-redir '=https' --tlsv1.2 \
    --max-filesize 20971520 --output "$WORK/archive.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/0.13.3/$ARCHIVE"
fi
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL=$(sha256sum "$WORK/archive.tar.gz" | cut -d ' ' -f 1)
else
  ACTUAL=$(shasum -a 256 "$WORK/archive.tar.gz" | cut -d ' ' -f 1)
fi
[ "$ACTUAL" = "$SHA" ] || { printf '%s\n' 'uv SHA-256 mismatch. Installation stopped.' >&2; exit 1; }
# Stream ONE exact archive member; no arbitrary archive paths are extracted.
tar -xOzf "$WORK/archive.tar.gz" "$MEMBER" > "$WORK/uv"
chmod 700 "$WORK/uv"
export UV_NO_CONFIG=1 UV_PYTHON_INSTALL_BIN=0 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export UV_PYTHON_INSTALL_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/local-ai-studio/bootstrap-python"
export UV_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/local-ai-studio/bootstrap-uv"
CHECKOUT=
[ -f "$SOURCE/package-manifest.json" ] || CHECKOUT=--source-checkout
"$WORK/uv" run --no-config --no-project --python 3.12.15 \
  "$SOURCE/scripts/native/bootstrap.py" install --source "$SOURCE" --uv "$WORK/uv" --accept $CHECKOUT "$@"
