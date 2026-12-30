"""Atelier Link: lets companion apps (NAI Dreamweaver Studio, Comix Assembly) work with the library.

How a companion app finds and talks to AI Atelier — see docs/LINK.md for the full contract:

* While AI Atelier runs it writes ``link.json`` into its data folder:
  ``{"app": "AI Atelier", "version", "port", "url", "token", "pid"}``. The file is readable only by
  this user and is removed when AI Atelier stops.
* Requests to ``/api/link/...`` must carry the token in the ``X-Atelier-Token`` header.
* Tags can also travel *inside* a PNG: a text chunk with the keyword ``AI Atelier`` holding
  ``{"v": 1, "status": "candidate", "fav": true, "projects": [{"uuid": "…", "name": "…"}]}``.
  It is applied once, when AI Atelier first indexes that file, so it works even when AI Atelier
  wasn't running at the time the file was saved.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import uuid

from .db import STATUS_BY_KEY, STATUSES

LINK_FILE = "link.json"
CHUNK_KEY = "AI Atelier"
PENDING_TTL = 15 * 60          # a tag request for a file that isn't indexed yet waits this long
STATUS_KEY = {s[0]: s[1] for s in STATUSES}


def status_code(v):
    """'candidate' / 1 / '1' -> 1; None / unknown -> None."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v in STATUS_KEY else None
    s = str(v).strip().lower()
    if s.isdigit():
        return int(s) if int(s) in STATUS_KEY else None
    return STATUS_BY_KEY.get(s)


def parse_chunk(raw: dict):
    """The tags a companion app wrote into the image, or None."""
    text = (raw or {}).get(CHUNK_KEY)
    if not text:
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


class Link:
    def __init__(self, app):
        self.app = app
        self.token = secrets.token_urlsafe(24)
        self.path = os.path.join(app.data_dir, LINK_FILE)
        self._pending: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()
        self._outbox: dict[str, list[dict]] = {}   # companion app -> images waiting to be picked up
        self._seen: dict[str, float] = {}          # companion app -> last time it asked for its outbox

    # ------------------------------------------------------------ send to a companion app
    def send(self, app_key: str, items: list[dict]):
        """Queue images for a companion app (it picks them up with GET outbox?app=...)."""
        with self._lock:
            box = self._outbox.setdefault(app_key, [])
            have = {i["id"] for i in box}
            box += [i for i in items if i["id"] not in have]
            del box[:-500]
            return len(box)

    def take_outbox(self, app_key: str):
        with self._lock:
            self._seen[app_key] = time.time()
            return self._outbox.pop(app_key, [])

    def connected(self, app_key: str, within: float = 8.0):
        return time.time() - self._seen.get(app_key, 0) < within

    # ------------------------------------------------------------ discovery file
    def publish(self, url):
        from .server import APP_NAME, VERSION
        data = {"app": APP_NAME, "version": VERSION, "port": self.app.port, "url": url,
                "token": self.token, "pid": os.getpid(), "started": time.time(), "link": 1}
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.path)

    def unpublish(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                if json.load(f).get("pid") != os.getpid():
                    return                      # another instance owns it now
            os.remove(self.path)
        except (OSError, ValueError):
            pass

    def authorized(self, headers):
        got = headers.get("X-Atelier-Token") or ""
        return bool(got) and secrets.compare_digest(got, self.token)

    # ------------------------------------------------------------ projects
    def resolve_projects(self, refs, create=True):
        """[{"id"|"uuid"|"name"}] -> project ids (creating projects by name when allowed)."""
        out = []
        c = self.app.db.conn()
        for ref in refs or []:
            if isinstance(ref, (int, str)):
                ref = {"id": ref} if str(ref).isdigit() else {"name": ref}
            pid = None
            if ref.get("uuid"):
                row = c.execute("SELECT id FROM projects WHERE uuid=?", (ref["uuid"],)).fetchone()
                pid = row and row[0]
            if pid is None and ref.get("id") not in (None, ""):
                row = c.execute("SELECT id FROM projects WHERE id=?", (int(ref["id"]),)).fetchone()
                pid = row and row[0]
            if pid is None and (ref.get("name") or "").strip():
                row = c.execute("SELECT id FROM projects WHERE name=? COLLATE NOCASE",
                                (ref["name"].strip(),)).fetchone()
                pid = row and row[0]
                if pid is None and create:
                    pid = self.app.project_create(ref["name"], ref.get("color"), ref.get("uuid"))
            if pid is not None and pid not in out:
                out.append(pid)
        return out

    def apply(self, ids, tags, create=True):
        """Apply {"status", "fav", "projects"} to image ids. Returns the project ids used."""
        if not ids or not tags:
            return []
        pids = self.resolve_projects(tags.get("projects") or [], create)
        fav = tags.get("fav")
        self.app.db.apply_tags(ids, fav=None if fav is None else bool(fav),
                               status=status_code(tags.get("status")), add_projects=pids)
        self.app.tag_gen += 1
        return pids

    # ------------------------------------------------------------ new files
    def remember(self, path, tags):
        """Tags for a file that isn't indexed yet: applied as soon as the scanner finds it."""
        key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            now = time.time()
            for k in [k for k, (t, _) in self._pending.items() if now - t > PENDING_TTL]:
                del self._pending[k]
            self._pending[key] = (now, tags)

    def take(self, path):
        key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            hit = self._pending.pop(key, None)
        return hit[1] if hit else None

    def on_new_images(self, items):
        """Called by the scanner after newly added rows were committed: [(id, path, raw_texts)]."""
        for iid, path, raw in items:
            tags = self.take(path) or parse_chunk(raw)
            if tags:
                try:
                    self.apply([iid], tags)
                except Exception as e:      # a bad chunk must never stop indexing
                    print("  ! could not apply tags from", path, "—", e)


def new_uuid():
    return str(uuid.uuid4())
