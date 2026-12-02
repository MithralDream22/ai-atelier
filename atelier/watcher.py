"""Live folder watching (inotify / ReadDirectoryChangesW / FSEvents via the
'watchdog' package). Events are debounced, then only the affected files are
indexed. Without watchdog the app falls back to periodic rescans."""
from __future__ import annotations

import os
import threading
import time

from .metadata import IMAGE_EXTS

SETTLE = 1.0      # seconds a file must be quiet before it is indexed


class FolderWatcher:
    def __init__(self, scanner, db, skip_dirs=()):
        self.scanner, self.db = scanner, db
        self.skip = [os.path.abspath(s) for s in skip_dirs]
        self.available = False
        self.error = None
        self._files: dict[str, float] = {}
        self._gone: dict[str, float] = {}
        self._rescan: dict[int, float] = {}
        self._lock = threading.Lock()
        self._observer = None
        self._watched: set[str] = set()
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception as e:  # not installed
            self.error = f"watchdog not available ({e})"
            return
        outer = self

        class Handler(FileSystemEventHandler):
            def __init__(self, fid):
                self.fid = fid

            def on_any_event(self, event):
                outer._event(self.fid, event)

        self._Handler = Handler
        self._Observer = Observer
        self.available = True
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def _relevant(self, path):
        if not path:
            return False
        p = os.path.abspath(path)
        if any(p == s or p.startswith(s + os.sep) for s in self.skip):
            return False
        return os.path.splitext(p)[1].lower() in IMAGE_EXTS

    def _event(self, fid, ev):
        now = time.time()
        et = ev.event_type
        if et in ("opened", "closed_no_write"):
            return
        src = os.fsdecode(ev.src_path) if ev.src_path else ""
        dest = os.fsdecode(getattr(ev, "dest_path", "") or "")
        with self._lock:
            if ev.is_directory:
                if et in ("moved", "deleted", "created"):
                    self._rescan[fid] = now
                return
            if et in ("created", "modified", "closed"):
                if self._relevant(src):
                    self._files[src] = now
            elif et == "moved":
                if self._relevant(dest):
                    self._files[dest] = now
                if self._relevant(src):
                    self._gone[src] = now
            elif et == "deleted":
                if self._relevant(src):
                    self._gone[src] = now

    def _flush_loop(self):
        while True:
            time.sleep(0.4)
            now = time.time()
            with self._lock:
                files = [p for p, t in self._files.items() if now - t >= SETTLE]
                for p in files:
                    del self._files[p]
                gone = [p for p, t in self._gone.items() if now - t >= SETTLE]
                for p in gone:
                    del self._gone[p]
                rescans = [f for f, t in self._rescan.items() if now - t >= 2.5]
                for f in rescans:
                    del self._rescan[f]
            if files:
                self.scanner.request_paths(files)
            if gone:
                self.scanner.request_gone(gone)
            if rescans:
                self.scanner.request(rescans)

    def sync(self):
        """(Re)start watching whenever the folder list changes."""
        if not self.available:
            return
        folders = {os.path.abspath(f["path"]): f["id"] for f in self.db.folders()}
        if set(folders) == self._watched and self._observer is not None:
            return
        try:
            if self._observer is not None:
                self._observer.stop()
                self._observer.join(timeout=5)
            obs = self._Observer()
            for path, fid in folders.items():
                if os.path.isdir(path):
                    obs.schedule(self._Handler(fid), path, recursive=True)
            obs.daemon = True
            obs.start()
            self._observer = obs
            self._watched = set(folders)
            self.error = None
        except Exception as e:  # e.g. inotify watch limit reached
            self.error = str(e)
            self._observer = None
            self._watched = set()

    @property
    def active(self):
        return self.available and self._observer is not None and self.error is None
