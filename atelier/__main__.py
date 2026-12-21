"""AI Atelier.  Run with:  python -m atelier  [--port 8642] [--data-dir DIR]"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

APP_NAME = "AI Atelier"


def _running_version(port: int):
    """Version of an AI Atelier server already listening on this port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            d = json.load(r)
            return (d.get("version") or "?") if d.get("app") == APP_NAME else None
    except Exception:
        return None


def _stop_running(port: int) -> bool:
    """Ask an older running instance to quit and wait until the port is free."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass
    for _ in range(40):
        time.sleep(0.25)
        if _running_version(port) is None:
            time.sleep(0.5)
            return True
    return False


def _find_chromium():
    names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
             "brave-browser", "brave", "microsoft-edge", "microsoft-edge-stable", "vivaldi",
             "msedge", "chrome"]
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    if sys.platform.startswith("win"):
        for base in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            for rel in (r"Microsoft\Edge\Application\msedge.exe",
                        r"Google\Chrome\Application\chrome.exe",
                        r"BraveSoftware\Brave-Browser\Application\brave.exe"):
                p = os.path.join(base, rel)
                if base and os.path.exists(p):
                    return p
    if sys.platform == "darwin":
        for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium"):
            if os.path.exists(p):
                return p
    return None


def open_ui(url: str, mode: str, port: int = 0, data_dir: str = ""):
    if mode == "none":
        return
    if mode == "app":
        exe = _find_chromium()
        if exe:
            from .desktop import APP_HOST, WM_CLASS
            from .server import clean_env
            args = [exe]
            if sys.platform.startswith("linux") and port and data_dir:
                # A dedicated browser profile gives the window its own process and window
                # class, and the special host gives it its own Wayland app id, so the task
                # bar can show AI Atelier's icon instead of the browser's.
                args += [f"--app=http://{APP_HOST}:{port}/",
                         f"--user-data-dir={os.path.join(data_dir, 'browser')}",
                         f"--class={WM_CLASS}", "--no-first-run", "--no-default-browser-check"]
            else:
                args += [f"--app={url}"]
            print(f"  app window: {exe}")
            try:
                subprocess.Popen(args, env=clean_env(), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                return
            except Exception:
                pass
    webbrowser.open(url)


def main():
    from .db import Database, default_data_dir
    from .scanner import Scanner
    from .server import App, serve
    from .thumbs import ThumbService
    from .watcher import FolderWatcher

    ap = argparse.ArgumentParser(prog="atelier", description="AI Atelier — local AI image library")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to bind (default 127.0.0.1 = this computer only)")
    ap.add_argument("--port", type=int, default=8642)
    ap.add_argument("--data-dir", default=os.environ.get("ATELIER_DATA") or default_data_dir(),
                    help="where the index, notes and thumbnail cache are stored")
    ap.add_argument("--thumb-size", type=int, default=384)
    ap.add_argument("--workers", type=int, default=0, help="thumbnail worker processes")
    ap.add_argument("--watch", type=int, default=0,
                    help="full rescan interval in seconds (default: 300 with live watching, "
                         "60 without; 0 = default)")
    ap.add_argument("--browser", choices=["app", "tab", "none"], default="app",
                    help="open as an app window (Chrome/Edge/Chromium/Brave), a normal tab, or not at all")
    ap.add_argument("--no-browser", action="store_true", help="same as --browser none")
    ap.add_argument("--exit-when-idle", action="store_true",
                    help="stop the server shortly after the last window is closed")
    ap.add_argument("--shell", choices=["", "electron"], default="",
                    help=argparse.SUPPRESS)   # started by the desktop app: quit when stdin closes
    ap.add_argument("--add", action="append", default=[], help="add a folder to the library")
    ap.add_argument("--gimp", default=os.environ.get("ATELIER_GIMP", ""),
                    help='command that starts GIMP (default: found automatically), e.g. "flatpak run org.gimp.GIMP"')
    ap.add_argument("--no-desktop-entry", action="store_true",
                    help="Linux: don't install the menu entry / icon used by task bars")
    ap.add_argument("--remove-desktop-entry", action="store_true",
                    help="Linux: remove the menu entry, icon and KDE window rule, then exit")
    a = ap.parse_args()
    mode = "none" if a.no_browser else a.browser
    if a.remove_desktop_entry:
        from .desktop import uninstall
        for item in uninstall():
            print("removed", item)
        print("Desktop integration removed.")
        return

    if a.host in ("127.0.0.1", "localhost"):
        from .server import VERSION
        running = _running_version(a.port)
        if running == VERSION:
            url = f"http://127.0.0.1:{a.port}/"
            print(f"{APP_NAME} is already running: {url}")
            open_ui(url, mode, a.port, a.data_dir)
            return
        if running:
            print(f"Stopping the older {APP_NAME} {running} that is still running…")
            if not _stop_running(a.port):
                print(f"The older version did not stop. Close it, or start with --port {a.port + 1}")
                sys.exit(1)

    os.makedirs(a.data_dir, exist_ok=True)
    db = Database(os.path.join(a.data_dir, "library.db"))
    thumbs = ThumbService(os.path.join(a.data_dir, f"thumbs{a.thumb_size}"), a.thumb_size,
                          a.workers or None)
    scanner = Scanner(db, thumbs, skip_dirs=[a.data_dir])
    app = App(db, scanner, thumbs, a.data_dir)
    app.gimp_cmd = a.gimp
    watcher = FolderWatcher(scanner, db, skip_dirs=[a.data_dir])
    app.watcher = watcher

    for path in a.add:
        try:
            scanner.add_folder(path)
        except ValueError as e:
            print("  !", e)

    try:
        httpd = serve(app, a.host, a.port)
    except OSError as e:
        print(f"Could not listen on port {a.port}: {e}\nTry:  --port 8643")
        sys.exit(1)
    url = f"http://{'127.0.0.1' if a.host in ('0.0.0.0', '::') else a.host}:{app.port}/"
    print(f"\n  {APP_NAME}  {url}\n  data: {a.data_dir}\n  Press Ctrl+C to stop.\n", flush=True)
    try:
        app.link.publish(url)           # companion apps find AI Atelier through link.json
    except OSError as e:
        print("  ! could not write link.json:", e)
    if a.shell:
        print(f"ATELIER_READY {url}", flush=True)

        def stdin_watch():               # the desktop app holds our stdin open; EOF = it went away
            try:
                while sys.stdin.buffer.read(4096):
                    pass
            except Exception:
                pass
            app.quit_event.set()
        threading.Thread(target=stdin_watch, daemon=True).start()

    watcher.sync()
    if watcher.available and not watcher.active:
        print("  ! live folder watching unavailable:", watcher.error)
    scanner.request(None)

    interval = a.watch or (300 if watcher.active else 60)

    def periodic():
        while True:
            time.sleep(interval)
            if not scanner.status.get("running"):
                scanner.request(None)
    threading.Thread(target=periodic, daemon=True).start()

    def quitter():
        app.quit_event.wait()
        time.sleep(0.3)
        httpd.shutdown()
    threading.Thread(target=quitter, daemon=True).start()

    if a.exit_when_idle and not a.shell:
        # A monotonic clock, and every jump between two checks is treated as sleep: after the
        # computer wakes up, the window gets a fresh grace period instead of finding the server gone.
        started = time.monotonic()

        def idle_watch():
            seen_at = None               # monotonic time we last noticed a poll
            seen_val = app.last_seen
            last = time.monotonic()
            nonlocal started
            while not app.quit_event.is_set():
                time.sleep(2)
                now = time.monotonic()
                if now - last > 10:      # we were suspended (or starved): restart all timers
                    last = now
                    if seen_at is not None or app.last_seen:
                        seen_at = now
                    else:
                        started = now
                    continue
                last = now
                if app.last_seen != seen_val:
                    seen_val = app.last_seen
                    seen_at = now
                if seen_at is None:
                    if now - started > 120:                       # no window ever connected
                        app.quit_event.set()
                elif app.bye_at > seen_val and time.time() - app.bye_at > 8 and now - seen_at > 8:
                    app.quit_event.set()                          # window closed, not reopened
                elif now - seen_at > 180:                         # background tabs poll at least 1/min
                    app.quit_event.set()
        threading.Thread(target=idle_watch, daemon=True).start()

    if sys.platform.startswith("linux") and not a.no_desktop_entry:
        try:
            from .desktop import install
            install(None if a.shell else (_find_chromium() if mode == "app" else None), electron=bool(a.shell))
        except Exception as e:
            print("  ! could not install the desktop entry:", e)
    if not a.shell:
        threading.Timer(0.5, lambda: open_ui(url, mode, app.port, a.data_dir)).start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        app.link.unpublish()
        thumbs.shutdown()
        httpd.server_close()
        print(f"{APP_NAME} stopped.")


if __name__ == "__main__":
    main()
