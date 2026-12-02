"""Import favorites and tags from Breadboard.

Breadboard stores user tags as XMP sidecar files in ``~/__breadboard__/gm/user``,
named by an IPFS-style content id of each image:
CIDv1(dag-pb, sha256(dag-pb-encode(file bytes))). We hash every library image
the same way and match. The tag "favorite" becomes a AI Atelier favorite; every
other tag becomes a project of the same name.
"""
from __future__ import annotations

import base64
import glob
import hashlib
import html
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

DEFAULT_STORE = os.path.join(os.path.expanduser("~"), "__breadboard__", "gm", "user")
_SUBJECT = re.compile(r"<dc:subject[^>]*>(.*?)</dc:subject>", re.S)
_LI = re.compile(r"<rdf:li[^>]*>(.*?)</rdf:li>", re.S)


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def breadboard_cid(path: str, size: int | None = None) -> str:
    if size is None:
        size = os.path.getsize(path)
    h = hashlib.sha256()
    h.update(b"\x0a" + _varint(size))
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    raw = b"\x01\x70\x12\x20" + h.digest()
    return "b" + base64.b32encode(raw).decode().lower().rstrip("=")


def read_store(store: str):
    tags = {}
    for p in glob.glob(os.path.join(store, "*.xmp")):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                xmp = f.read()
        except OSError:
            continue
        m = _SUBJECT.search(xmp)
        if not m:
            continue
        vals = [html.unescape(v).strip() for v in _LI.findall(m.group(1))]
        vals = [v for v in vals if v]
        if vals:
            tags[os.path.splitext(os.path.basename(p))[0]] = vals
    return tags


class BreadboardImporter:
    def __init__(self, app):
        self.app = app
        self.status = {"running": False, "done": 0, "total": 0, "message": "", "finished": None}

    def start(self, store: str | None = None):
        store = os.path.expanduser(store or DEFAULT_STORE)
        if self.status["running"]:
            raise ValueError("An import is already running")
        if not os.path.isdir(store):
            raise ValueError(f"Breadboard data not found at {store}")
        tags = read_store(store)
        if not tags:
            raise ValueError("Breadboard has no favorites or tags stored on this computer")
        self.status = {"running": True, "done": 0, "total": 0, "message": "Hashing images…",
                       "finished": None}
        threading.Thread(target=self._run, args=(tags,), daemon=True).start()
        return len(tags)

    def _run(self, tags):
        app, db = self.app, self.app.db
        try:
            rows = db.conn().execute("SELECT id, path, size FROM images WHERE missing=0").fetchall()
            self.status["total"] = len(rows)
            matches = {}

            def work(row):
                iid, path, size = row
                try:
                    c = breadboard_cid(path, size)
                except OSError:
                    return None
                return (iid, tags[c]) if c in tags else None

            with ThreadPoolExecutor(4) as pool:
                for res in pool.map(work, rows, chunksize=16):
                    self.status["done"] += 1
                    if res:
                        matches[res[0]] = res[1]
            favs = [i for i, t in matches.items() if any(x.lower() == "favorite" for x in t)]
            by_tag = {}
            for i, t in matches.items():
                for x in t:
                    if x.lower() != "favorite":
                        by_tag.setdefault(x, []).append(i)
            if favs:
                db.apply_tags(favs, fav=True)
            for name, ids in by_tag.items():
                pid = app.project_create(name)
                db.apply_tags(ids, add_projects=[pid])
            app.tag_gen += 1
            app.scanner.generation += 1
            self.status.update(
                running=False, finished=time.time(),
                message=f"Breadboard import: {len(matches):,} images matched · {len(favs):,} favorites"
                        + (f" · {len(by_tag)} tags → projects" if by_tag else ""))
        except Exception as e:
            self.status.update(running=False, finished=time.time(), message=f"Import failed: {e}")
