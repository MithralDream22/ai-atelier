#!/bin/bash
# Runs inside the Android emulator job: installs the APK, gives it file access, adds test images,
# starts the app and checks the library server, the web interface and the link provider.
set -x
APK="$1"; OUT="$2"; PKG=io.github.mithraldream22.aiatelier
mkdir -p "$OUT"
adb install -r "$APK" || exit 1
adb shell appops set --uid $PKG MANAGE_EXTERNAL_STORAGE allow
adb shell mkdir -p /sdcard/Pictures/NovelAI
for f in android/ci/images/*.png; do adb push "$f" /sdcard/Pictures/NovelAI/; done
adb shell am start -n $PKG/.MainActivity
ok=""
for i in $(seq 1 90); do
  sleep 2
  adb forward tcp:8642 tcp:8642 >/dev/null 2>&1
  if curl -sf http://127.0.0.1:8642/api/state > "$OUT/state.json"; then ok=1; break; fi
done
adb logcat -d -s python.stdout python.stderr AndroidRuntime chromium > "$OUT/logcat.txt"
[ -n "$ok" ] || { echo "server did not start"; tail -80 "$OUT/logcat.txt"; exit 1; }
cat "$OUT/state.json"; echo
sleep 15
curl -s "http://127.0.0.1:8642/api/images" > "$OUT/images.json"; head -c 400 "$OUT/images.json"; echo
ID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['ids'][0])" "$OUT/images.json" 2>/dev/null || true)
[ -n "$ID" ] && curl -s -o "$OUT/thumb.jpg" -w "thumb: %{http_code} %{content_type}\n" "http://127.0.0.1:8642/thumb/$ID"
adb shell content call --uri content://$PKG.link --method link > "$OUT/provider-link.txt"; cat "$OUT/provider-link.txt"
adb shell content call --uri content://$PKG.link --method request --extra route:s:info > "$OUT/provider-info.txt"; head -c 600 "$OUT/provider-info.txt"; echo
adb exec-out screencap -p > "$OUT/1-grid.png"
adb shell input tap 400 300; sleep 3
adb exec-out screencap -p > "$OUT/2-tap.png"
adb shell input keyevent KEYCODE_BACK; sleep 2
adb exec-out screencap -p > "$OUT/3-back.png"
adb logcat -d -s python.stdout python.stderr AndroidRuntime chromium > "$OUT/logcat.txt"
grep -c "Traceback" "$OUT/logcat.txt" || true
[ -n "$ID" ]
