#!/bin/bash
# Caesar (eski adı AutoEdit) kurulumu (macOS, DaVinci Resolve Studio 19/20)
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/Library/Application Support/AutoEdit"
SCRIPTS="$HOME/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility"

echo "==> 1/5 Homebrew ve ffmpeg"
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew yok. Kurun: https://brew.sh  — sonra bu betiği tekrar çalıştırın."; exit 1
fi
command -v ffmpeg >/dev/null 2>&1 || brew install ffmpeg

echo "==> 2/5 Python 3.11+"
PY=""
for c in python3.12 python3.11 python3.13 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then brew install python@3.12; PY="$(brew --prefix)/bin/python3.12"; fi
echo "    $PY"

echo "==> 3/5 Uygulama dosyaları -> $APP/app"
mkdir -p "$APP"
rm -rf "$APP/app"
mkdir -p "$APP/app"
cp -R "$SRC/autoedit" "$SRC/worker" "$SRC/assets" "$SRC/config.default.json" "$SRC/run_cli.py" "$APP/app/"

echo "==> 4/5 Worker ortamı (Whisper, OpenCV, Claude SDK, SVG çizici) — birkaç dakika sürebilir"
[ -d "$APP/venv" ] || "$PY" -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$SRC/requirements-worker.txt"

if [ ! -f "$APP/config.json" ]; then
  printf '{\n  "worker_python": "%s"\n}\n' "$APP/venv/bin/python" > "$APP/config.json"
fi

if [ ! -f "$APP/anthropic_key" ]; then
  read -r -p "    Claude API anahtarı (boş bırakılırsa Claude hesabınız kullanılır): " KEY || true
  if [ -n "${KEY:-}" ]; then echo "$KEY" > "$APP/anthropic_key"; chmod 600 "$APP/anthropic_key"; fi
fi

echo "==> 5/5 Resolve menüsüne ekleniyor"
mkdir -p "$SCRIPTS"
cp "$SRC/Caesar.py" "$SCRIPTS/Caesar.py"
rm -f "$SCRIPTS/AutoEdit.py"  # eski ad: menüde iki kez görünmesin

echo
echo "Kurulum tamam."
echo "  • Resolve'u yeniden başlatın → Workspace > Scripts > Utility > Caesar"
echo "  • Whisper modeli ilk çalıştırmada indirilir (large-v3 ≈ 3 GB)."
echo "  • Ayarlar: $APP/config.json"
