"""AI Atelier on Android: the same server as on the desktop, started inside the Android app.

The Kotlin side (android/) starts Python through Chaquopy and calls :func:`start` once per process;
the app's WebView then shows ``url()``. Companion apps (Comix Assembly) ask the app's content
provider, which answers with :func:`link_info` — the same port + token that ``link.json`` holds on the
desktop.
"""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("ATELIER_ANDROID", "1")

PREFERRED_PORT = 8642
DEFAULT_FOLDERS = ("Pictures", "Download", "DCIM")

_lock = threading.Lock()
_app = None
_httpd = None
_error = None


def start(data_dir: str, storage_root: str = "/storage/emulated/0") -> int:
    """Start the library and the server (once). Returns the port."""
    global _app, _httpd, _error
    with _lock:
        if _app is not None:
            return _app.port
        try:
            _start(data_dir, storage_root)
        except Exception as e:
            import traceback
            _error = traceback.format_exc()
            raise e
        return _app.port


def _start(data_dir, storage_root):
    global _app, _httpd
    from .db import Database
    from .scanner import Scanner
    from .server import App, serve
    from .thumbs import ThumbService
    from .watcher import FolderWatcher

    os.makedirs(data_dir, exist_ok=True)
    db = Database(os.path.join(data_dir, "library.db"))
    # Phones have fewer, slower cores to spare and no worker processes: a few threads
    thumbs = ThumbService(os.path.join(data_dir, "thumbs384"), 384,
                          max(2, min(4, (os.cpu_count() or 4) // 2)), threads_only=True)
    scanner = Scanner(db, thumbs, skip_dirs=[data_dir])
    app = App(db, scanner, thumbs, data_dir)
    watcher = FolderWatcher(scanner, db, skip_dirs=[data_dir])
    app.watcher = watcher

    first_run = not db.folders()
    if first_run:
        for name in DEFAULT_FOLDERS:
            path = os.path.join(storage_root, name)
            if os.path.isdir(path):
                try:
                    scanner.add_folder(path)
                except ValueError:
                    pass

    try:
        httpd = serve(app, "127.0.0.1", PREFERRED_PORT)
    except OSError:
        httpd = serve(app, "127.0.0.1", 0)           # someone else has 8642: any free port
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    try:
        app.link.publish(f"http://127.0.0.1:{app.port}/")
    except OSError:
        pass

    try:
        watcher.sync()
    except Exception:
        pass
    scanner.request(None)
    interval = 300 if watcher.active else 90

    def periodic():
        while True:
            time.sleep(interval)
            if not scanner.status.get("running"):
                scanner.request(None)
    threading.Thread(target=periodic, daemon=True).start()
    _app, _httpd = app, httpd


def rescan():
    """Called when the app comes back to the foreground: pick up new files quickly."""
    if _app is not None and not _app.scanner.status.get("running"):
        _app.scanner.request(None)


def url() -> str:
    return f"http://127.0.0.1:{_app.port}/" if _app else ""


def link_info() -> str:
    """What a companion app needs to talk to AI Atelier (the same as link.json on the desktop)."""
    from .server import APP_NAME, VERSION
    import json
    if _app is None:
        return "{}"
    return json.dumps({"app": APP_NAME, "version": VERSION, "link": 1, "port": _app.port,
                       "url": url(), "token": _app.link.token})


def error() -> str:
    return _error or ""
