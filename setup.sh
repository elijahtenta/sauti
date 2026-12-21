#!/bin/bash
# Sets up Sauti on this Mac. Run once from the Sauti folder:  bash setup.sh
#
# What it does, all inside your user account (no sudo):
#   1. makes a private Python environment in this folder (.venv)
#   2. installs the speech library (mlx-audio) and the window part (pywebview) into it
#   3. downloads the voice model once (about 1 to 3 GB) so it runs offline after
#   4. adds a "sauti" terminal command in ~/.local/bin
#   5. adds "Sauti.app" to ~/Applications: opens in its own window, no browser
set -euo pipefail
cd "$(dirname "$0")"
HERE="$(pwd)"
MODEL="mlx-community/Chatterbox-TTS-fp16"

fail() { echo "Setup stopped: $1" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || fail "Sauti runs on a Mac."
[ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ] \
  || fail "this needs a Mac with Apple Silicon (M1 or newer). This Mac has an Intel chip."

# ---- 1. find Python 3.11 to 3.13: on the PATH first, then the usual places ----
PY=""
for candidate in python3.13 python3.12 python3.11 python3 \
    "$HOME"/.local/share/uv/python/cpython-3.1[123]*/bin/python3.1[123] \
    /opt/homebrew/bin/python3.1[123] /usr/local/bin/python3.1[123] \
    /Library/Frameworks/Python.framework/Versions/3.1[123]/bin/python3; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)' 2>/dev/null; then
    PY="$(command -v "$candidate")"; break
  fi
done
UV="$(command -v uv || true)"
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
if [ -z "$PY" ] && [ -n "$UV" ]; then
  echo "Making the environment with uv (Python 3.12)..."
  "$UV" venv --python 3.12 .venv
elif [ -z "$PY" ]; then
  fail "Python 3.11, 3.12 or 3.13 is needed. Install one (for example: brew install python@3.12) and run 'bash setup.sh' again."
else
  echo "Making the environment with $PY..."
  "$PY" -m venv .venv
fi

# ---- 2. install the speech library ----
if [ -x .venv/bin/pip ]; then
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet "mlx-audio>=0.6.12" "pywebview>=5"
else
  "$UV" pip install --python .venv/bin/python "mlx-audio>=0.6.12" "pywebview>=5"
fi

# ---- 3. download the voice model once ----
echo "Downloading the voice model (one time, about 1 to 3 GB)..."
.venv/bin/python -c "from mlx_audio.tts.utils import load_model; load_model('$MODEL')" \
  || echo "The model did not download now. It will try again the first time you press Speak."

# ---- stop an older Sauti that is still running in the background ----
curl -s -m 3 -X POST -H "X-Sauti: 1" -d '{}' http://127.0.0.1:47860/api/quit >/dev/null 2>&1 || true

# ---- 4. terminal command ----
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/sauti" <<EOF
#!/bin/bash
cd "$HERE" && exec "$HERE/.venv/bin/python" -m sauti.cli "\$@"
EOF
chmod +x "$HOME/.local/bin/sauti"

# ---- 5. the app ----
APP="$HOME/Applications/Sauti.app"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Sauti</string>
  <key>CFBundleDisplayName</key><string>Sauti</string>
  <key>CFBundleIdentifier</key><string>local.sauti.app</string>
  <key>CFBundleExecutable</key><string>Sauti</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleIconFile</key><string>Sauti</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Sauti records a short sample of your voice so it can speak in it. The recording stays on this Mac.</string>
</dict></plist>
EOF
cat > "$APP/Contents/MacOS/Sauti" <<EOF
#!/bin/bash
# Opens Sauti in its own window. Closing the window quits it.
mkdir -p "\$HOME/Library/Logs"
cd "$HERE" || exit 1
exec "$HERE/.venv/bin/python" -m sauti.cli app >> "\$HOME/Library/Logs/Sauti.log" 2>&1
EOF
chmod +x "$APP/Contents/MacOS/Sauti"

# the app's icon: the white Sauti logo, built with macOS's own tools
(
  ICONSET="$(mktemp -d)/Sauti.iconset"
  mkdir -p "$ICONSET" "$APP/Contents/Resources"
  for size in 16 32 128 256 512; do
    sips -z $size $size "$HERE/sauti/web/logo.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    double=$((size * 2))
    sips -z $double $double "$HERE/sauti/web/logo.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/Sauti.icns"
  touch "$APP"
) || echo "The app works, but its icon could not be made. It will show a plain icon."

echo
echo "Done. Open \"Sauti\" from Spotlight, or run:  sauti app"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "To use the sauti command, add this line to ~/.zshrc:  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
