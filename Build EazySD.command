#!/bin/bash
# Builds EazySD.app from this folder and puts a copy on the Desktop.
cd "$(dirname "$0")" || exit 1
echo "== Building EazySD from $(pwd)"

need='import PyInstaller, webview, PIL, AppKit, WebKit'
PY=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
  if [ -x "$c" ] && "$c" -c "$need" >/dev/null 2>&1; then PY="$c"; break; fi
done

if [ -z "$PY" ]; then
  # Use the Python that already has PyInstaller (the one used for earlier builds), else the first python3
  for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
    if [ -x "$c" ] && "$c" -c "import PyInstaller" >/dev/null 2>&1; then PY="$c"; break; fi
  done
  [ -z "$PY" ] && PY="$(command -v python3)"
  echo "== Installing build tools for $PY (pywebview, PyInstaller, Pillow)"
  "$PY" -m pip install --upgrade pywebview pyinstaller Pillow \
    || "$PY" -m pip install --user --upgrade pywebview pyinstaller Pillow \
    || "$PY" -m pip install --user --break-system-packages --upgrade pywebview pyinstaller Pillow \
    || { echo "!! Couldn't install the build tools. Press Enter to close."; read; exit 1; }
  "$PY" -c "$need" || { echo "!! pywebview didn't install properly (see above). Press Enter to close."; read; exit 1; }
fi
echo "== Using $PY ($("$PY" --version))"

"$PY" -m PyInstaller SDCardImporter.spec --noconfirm --clean \
  || { echo "!! Build failed (see above). Press Enter to close."; read; exit 1; }

if [ ! -d dist/EazySD.app ]; then echo "!! dist/EazySD.app not found. Press Enter to close."; read; exit 1; fi

osascript -e 'tell application "EazySD" to quit' >/dev/null 2>&1
rm -rf "$HOME/Desktop/EazySD.app"
cp -R dist/EazySD.app "$HOME/Desktop/EazySD.app"
xattr -cr "$HOME/Desktop/EazySD.app" 2>/dev/null
echo
echo "== Done: EazySD.app is on your Desktop."
echo "You can close this window."
