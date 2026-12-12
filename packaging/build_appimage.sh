#!/usr/bin/env bash
# Build AI_Atelier-x86_64.AppImage
#
# Needs: bash, curl, internet access and uv (https://docs.astral.sh/uv/ —
#        install with:  curl -LsSf https://astral.sh/uv/install.sh | sh)
# Usage: packaging/build_appimage.sh            -> dist/AI_Atelier-x86_64.AppImage
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="${BUILD_DIR:-$ROOT/build}"
DIST="$ROOT/dist"
PYVER="${PYVER:-3.12}"
ARCH=x86_64
APPDIR="$BUILD/AppDir"
TOOLS="$BUILD/tools"

echo "==> Preparing $APPDIR"
rm -rf "${APPDIR:?}"
mkdir -p "$APPDIR/usr/app" "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
         "$APPDIR/usr/share/applications" "$TOOLS" "$DIST"

echo "==> Bundling a relocatable CPython $PYVER"
uv python install "$PYVER" >/dev/null
PYSRC="$(readlink -f "$(dirname "$(dirname "$(uv python find "$PYVER")")")")"
cp -a "$PYSRC" "$APPDIR/usr/python"
PY="$APPDIR/usr/python/bin/python3"
LIB="$APPDIR/usr/python/lib/python$PYVER"
rm -f "$LIB/EXTERNALLY-MANAGED"

echo "==> Installing dependencies"
"$PY" -s -m pip install --no-cache-dir --disable-pip-version-check -q -r "$ROOT/requirements.txt"

echo "==> Trimming unused parts of Python"
rm -rf "${LIB:?}"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data} \
       "${LIB:?}/site-packages"/pip "${LIB:?}/site-packages"/pip-*.dist-info \
       "${APPDIR:?}/usr/python/include" "${APPDIR:?}/usr/python/share"
rm -rf "${APPDIR:?}/usr/python/lib"/{libtcl*,libtk*,tcl*,tk*,itcl*,thread*} 2>/dev/null || true
rm -f "${LIB:?}"/lib-dynload/_tkinter*.so "${APPDIR:?}/usr/python/bin"/{idle*,pydoc*,2to3*,pip*,send2trash,watchmedo}
find "$APPDIR/usr/python" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "==> Copying AI Atelier"
cp -a "$ROOT/atelier" "$ROOT/static" "$ROOT/run_atelier.py" "$ROOT/requirements.txt" "$APPDIR/usr/app/"
find "$APPDIR/usr/app" -name "__pycache__" -type d -prune -exec rm -rf {} +
"$PY" -s -m compileall -q -j 0 "$APPDIR/usr/app" "$LIB" >/dev/null || true

install -m 755 "$ROOT/packaging/AppRun" "$APPDIR/AppRun"
cp "$ROOT/packaging/ai-atelier.desktop" "$APPDIR/ai-atelier.desktop"
cp "$ROOT/packaging/ai-atelier.desktop" "$APPDIR/usr/share/applications/"
cp "$ROOT/packaging/ai-atelier.png" "$APPDIR/ai-atelier.png"
cp "$ROOT/packaging/ai-atelier.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/"
ln -sf ai-atelier.png "$APPDIR/.DirIcon"

echo "==> Fetching appimagetool"
if [ ! -s "$TOOLS/appimagetool" ]; then
  curl -fsSL -o "$TOOLS/appimagetool" \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
fi
if [ ! -s "$TOOLS/runtime-$ARCH" ]; then
  curl -fsSL -o "$TOOLS/runtime-$ARCH" \
    https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-$ARCH
fi
chmod +x "$TOOLS/appimagetool"

echo "==> Packing"
OUT="$DIST/AI_Atelier-$ARCH.AppImage"
rm -f "$OUT"
ARCH=$ARCH "$TOOLS/appimagetool" --no-appstream --runtime-file "$TOOLS/runtime-$ARCH" "$APPDIR" "$OUT"
chmod +x "$OUT"
echo "==> Done: $OUT ($(du -h "$OUT" | cut -f1))"
