#!/bin/bash
# Build the ADU desktop app for macOS -> dist/ADU.app
#   packaging/build_mac.sh            build only
#   packaging/build_mac.sh --install  also copy it to /Applications
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Create the venv first: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }

"$PY" -m pip install -q pywebview pyinstaller qrcode pillow
[ -f assets/ADU.icns ] || "$PY" packaging/make_icons.py

"$PY" -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/ADU-mac.spec

# The app keeps its data in ~/Library/Application Support/ADU. On first build, bring over
# this folder's API key and chat history so the app starts where the web version left off.
DATA="$HOME/Library/Application Support/ADU"
mkdir -p "$DATA"
for f in .env adu_chats.json adu_pair_key.txt adu_model.json; do
  if [ -f "$f" ] && [ ! -f "$DATA/$f" ]; then cp "$f" "$DATA/$f"; echo "Copied $f to $DATA"; fi
done
chmod 600 "$DATA/.env" "$DATA/adu_pair_key.txt" 2>/dev/null || true

if [ "${1:-}" = "--install" ]; then
  rm -rf /Applications/ADU.app && cp -R dist/ADU.app /Applications/ && echo "Installed /Applications/ADU.app"
fi
echo "Built dist/ADU.app"
