#!/usr/bin/env bash
# Put a private, relocatable CPython with AI Atelier's dependencies into build/runtime/python,
# for the desktop app (electron-builder copies it into the app). Linux and Windows (Git Bash).
# Needs uv (https://docs.astral.sh/uv/).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYVER="${PYVER:-3.12}"
OUT="$ROOT/build/runtime/python"
rm -rf "$OUT"; mkdir -p "$(dirname "$OUT")"

uv python install "$PYVER" >/dev/null
EXE="$(uv python find "$PYVER")"
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) WIN=1; SRC="$(dirname "$EXE")" ;;
  *) WIN=0; SRC="$(readlink -f "$(dirname "$(dirname "$EXE")")")" ;;
esac
echo "==> Copying CPython $PYVER from $SRC"
cp -a "$SRC" "$OUT"
if [ "$WIN" = 1 ]; then PY="$OUT/python.exe"; LIB="$OUT/Lib"; else PY="$OUT/bin/python3"; LIB="$OUT/lib/python$PYVER"; fi
rm -f "$LIB/EXTERNALLY-MANAGED"

echo "==> Installing dependencies"
"$PY" -s -m pip install --no-cache-dir --disable-pip-version-check -q -r "$ROOT/requirements.txt"

echo "==> Trimming"
rm -rf "$LIB"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data} \
       "$LIB/site-packages"/pip "$LIB/site-packages"/pip-*.dist-info "$OUT/include" "$OUT/share" "$OUT/tcl" 2>/dev/null || true
if [ "$WIN" = 0 ]; then
  rm -rf "$OUT/lib"/{libtcl*,libtk*,tcl*,tk*,itcl*,thread*} 2>/dev/null || true
  rm -f "$LIB"/lib-dynload/_tkinter*.so "$OUT/bin"/{idle*,pydoc*,2to3*,pip*,send2trash,watchmedo}
else
  rm -f "$OUT"/DLLs/{_tkinter.pyd,tcl*.dll,tk*.dll} "$OUT"/Scripts/{pip*,send2trash*,watchmedo*} 2>/dev/null || true
fi
find "$OUT" -name "__pycache__" -type d -prune -exec rm -rf {} +
"$PY" -s -m compileall -q -j 0 "$LIB" >/dev/null 2>&1 || true
echo "==> Done: $OUT ($(du -sh "$OUT" | cut -f1))"
