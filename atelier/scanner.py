"""Folder indexing.

* Full scans walk every library folder and only parse new or modified files.
* Path scans handle individual files reported by the live folder watcher, so a
  freshly generated image shows up within about a second.
* Moved / renamed files keep their favorites, status and projects (matched by
  a fingerprint of size + first 64 KB).
* New images can be added to the "main project" automatically. Images found by
  the first scan of a newly added folder are never auto-assigned.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import metadata
from .metadata import IMAGE_EXTS, search_norm

BATCH = 400


def walk(root: str, skip: set[str]):
    """Yield (path, mtime, size) for all images below root."""
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                name = e.name
                if name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.path not in skip:
                            stack.append(e.path)
                    elif os.path.splitext(name)[1].lower() in IMAGE_EXTS:
                        st = e.stat()
                        if st.st_size > 0:
                            yield e.path, st.st_mtime, st.st_size
                except OSError:
                    continue


def _search_row(path, rec):
    if rec:
        base = search_norm(rec.get("prompt", ""))
        chars = " | ".join(search_norm(c.get("prompt", "")) for c in rec.get("chars", []))
        negs = [rec.get("negative", "")] + [c.get("negative", "") for c in rec.get("chars", [])]
        neg = " | ".join(search_norm(n) for n in negs if n)
    else:
        base = chars = neg = ""
    return base, chars, neg, search_norm(path.replace("\\", "/"))


def _parse(path, size):
    try:
        return metadata.extract(path, size)
    except Exception as e:  # unreadable / truncated file
        return {"width": 0, "height": 0, "fp": None, "record": None, "raw": {},
                "error": str(e)}


class Scanner:
    def __init__(self, db, thumbs, skip_dirs=(), io_workers=8):
        self.db = db
        self.thumbs = thumbs
        self.skip = {os.path.abspath(p) for p in skip_dirs}
        self.io_workers = io_workers
        self.generation = 0
        self.status = {"running": False, "phase": "idle", "done": 0, "total": 0,
                       "message": "", "finished": None}
        # main project auto-assignment (set by the app; None = off)
        self.auto_project = None
        self.auto_log = {"seq": 0, "project": None, "n": 0, "total": 0, "time": None}
        self.initial = set()            # folder ids whose first scan is pending
        self.on_new = None              # callback([(id, path, raw_texts)]) after new rows are committed (Atelier Link)
        self._q: queue.Queue = queue.Queue()
        self._pending = set()
        self._paths: set[str] = set()
        self._gone: set[str] = set()
        self._lock = threading.Lock()
        self._working = False
        threading.Thread(target=self._loop, daemon=True).start()

    def wait_until_idle(self, timeout=60.0):
        """Block until all queued scans have finished (used by tests and tools)."""
        end = time.time() + timeout
        while time.time() < end:
            if self._q.empty() and not self._working:
                time.sleep(0.05)
                if self._q.empty() and not self._working:
                    return True
            time.sleep(0.05)
        return False

    # ----------------------------------------------------------- requests
    def request(self, folder_ids=None):
        """Queue a full scan of the given folder ids (None = all folders)."""
        key = "all" if folder_ids is None else tuple(sorted(folder_ids))
        with self._lock:
            if key in self._pending or "all" in self._pending:
                return
            self._pending.add(key)
        self._q.put(key)

    def request_paths(self, paths):
        """Index specific files (created / modified / moved in)."""
        with self._lock:
            first = not self._paths
            self._paths |= set(paths)
        if first:
            self._q.put("paths")

    def request_gone(self, paths):
        with self._lock:
            first = not self._gone
            self._gone |= set(paths)
        if first:
            self._q.put("gone")

    def _loop(self):
        while True:
            key = self._q.get()
            self._working = True
            try:
                if key == "paths":
                    with self._lock:
                        paths, self._paths = self._paths, set()
                    if paths:
                        self.scan_paths(paths)
                elif key == "gone":
                    with self._lock:
                        paths, self._gone = self._gone, set()
                    if paths:
                        self.forget_paths(paths)
                else:
                    with self._lock:
                        self._pending.discard(key)
                    self.scan(None if key == "all" else list(key))
            except Exception as e:  # keep the thread alive
                try:
                    self.db.conn().rollback()   # never leave a write transaction open
                except Exception:
                    pass
                self.status.update(running=False, phase="error", message=str(e))
            finally:
                self._working = False
            self.thumbs.start_pregen(self.db)

    # ------------------------------------------------------------ helpers
    def _roots(self):
        roots = [(os.path.abspath(f["path"]), f["id"]) for f in self.db.folders()]
        roots.sort(key=lambda r: len(r[0]), reverse=True)
        return roots

    def _root_for(self, path, roots):
        for root, fid in roots:
            if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
                return fid
        return None

    def _ingest(self, work, move_candidates, check_disk_moves=False, progress=None, was_missing=(),
                revived=()):
        """Parse and store work items (path, mtime, size, folder_id, existing_id).
        Returns dict of counts and the set of ids that were moved."""
        db = self.db
        c = db.conn()
        counts = {"added": 0, "updated": 0, "moved": 0}
        moved_ids = set()
        with ThreadPoolExecutor(self.io_workers) as pool:
            for b in range(0, len(work), BATCH):
                batch = work[b:b + BATCH]
                results = list(pool.map(lambda w: _parse(w[0], w[2]), batch))
                fresh = []
                added = []
                with db.write_lock:
                    for (path, mtime, size, fid, iid), res in zip(batch, results):
                        rec = res["record"]
                        meta = db.pack_meta({"r": rec, "raw": res["raw"], "error": res.get("error")})
                        cols = dict(
                            folder_id=fid, path=path, dir=os.path.dirname(path),
                            name=os.path.basename(path), mtime=mtime, size=size,
                            fp=res["fp"], width=res["width"], height=res["height"],
                            source=rec and rec.get("source"), model=rec and rec.get("model"),
                            sampler=rec and rec.get("sampler"), seed=rec and rec.get("seed"),
                            steps=rec and rec.get("steps"), scale=rec and rec.get("scale"),
                            nchars=len(rec["chars"]) if rec else 0, meta=meta, missing=0)
                        if iid is None and res["fp"]:
                            if res["fp"] in move_candidates:
                                iid = move_candidates.pop(res["fp"])
                                moved_ids.add(iid)
                                if iid in was_missing and fid not in self.initial:
                                    fresh.append(iid)      # deleted earlier, back now = new arrival
                            elif check_disk_moves:
                                for oid, opath, omiss in c.execute(
                                        "SELECT id, path, missing FROM images WHERE fp=?", (res["fp"],)):
                                    if opath != path and not os.path.exists(opath):
                                        iid = oid
                                        moved_ids.add(iid)
                                        if omiss and fid not in self.initial:
                                            fresh.append(iid)
                                        break
                        if iid is None:
                            cur = c.execute(
                                f"INSERT INTO images({','.join(cols)}) "
                                f"VALUES({','.join('?' * len(cols))})", list(cols.values()))
                            iid = cur.lastrowid
                            counts["added"] += 1
                            added.append((iid, path, res["raw"]))
                            if fid not in self.initial:
                                fresh.append(iid)
                        else:
                            c.execute(f"UPDATE images SET {','.join(f'{k}=?' for k in cols)} "
                                      f"WHERE id=?", [*cols.values(), iid])
                            c.execute("DELETE FROM search WHERE rowid=?", (iid,))
                            if iid in revived and fid not in self.initial:
                                fresh.append(iid)          # deleted earlier, new file at same path
                            if iid in moved_ids:
                                counts["moved"] += 1
                            else:
                                self.thumbs.invalidate(iid)
                                counts["updated"] += 1
                        c.execute("INSERT INTO search(rowid, base, chars, neg, file) "
                                  "VALUES(?,?,?,?,?)", (iid, *_search_row(path, rec)))
                    c.commit()
                self._auto_assign(fresh)
                if added and self.on_new:
                    self.on_new(added)
                if progress:
                    progress(b + len(batch))
                self.generation += 1
        return counts, moved_ids

    def _auto_assign(self, ids):
        pid = self.auto_project
        if not ids or not pid:
            return
        try:
            self.db.apply_tags(ids, add_projects=[pid])
        except Exception:
            return
        log = self.auto_log
        log.update(seq=log["seq"] + 1, project=pid, n=len(ids), total=log["total"] + len(ids),
                   time=time.time())

    def _forget(self, ids):
        """Rows whose files disappeared: keep tagged ones as 'missing', drop the rest."""
        if not ids:
            return
        db = self.db
        with db.write_lock:
            c = db.conn()
            keep = set()
            for s in range(0, len(ids), 900):
                chunk = ids[s:s + 900]
                m2 = ",".join("?" * len(chunk))
                keep |= {r[0] for r in c.execute(
                    f"SELECT id FROM images WHERE id IN ({m2}) AND (fav=1 OR status<>0 OR "
                    f"EXISTS(SELECT 1 FROM image_projects ip WHERE ip.image_id=images.id))", chunk)}
            drop = [i for i in ids if i not in keep]
            c.executemany("UPDATE images SET missing=1 WHERE id=?", [(i,) for i in keep])
            c.executemany("DELETE FROM images WHERE id=?", [(i,) for i in drop])
            c.executemany("DELETE FROM search WHERE rowid=?", [(i,) for i in drop])
            c.commit()
        for i in drop:
            self.thumbs.invalidate(i)
        self.generation += 1

    # --------------------------------------------------------------- full scan
    def scan(self, folder_ids=None):
        db = self.db
        c = db.conn()
        folders = db.folders()
        if folder_ids is not None:
            folders = [f for f in folders if f["id"] in folder_ids]
        if not folders:
            return
        st = self.status
        st.update(running=True, phase="listing files", done=0, total=0, message="")
        t0 = time.time()

        fids = [f["id"] for f in folders]
        marks = ",".join("?" * len(fids))
        existing = {}
        for iid, path, mtime, size, missing in c.execute(
                f"SELECT id, path, mtime, size, missing FROM images "
                f"WHERE folder_id IN ({marks}) OR missing=1", fids):
            existing[path] = (iid, mtime, size, missing)

        all_roots = {os.path.abspath(f["path"]) for f in db.folders()}
        found = {}
        for f in folders:
            root = os.path.abspath(f["path"])
            skip = self.skip | {r for r in all_roots if r != root and r.startswith(root + os.sep)}
            for path, mtime, size in walk(root, skip):
                found[path] = (mtime, size, f["id"])
                if len(found) % 2000 == 0:
                    st["message"] = f"{len(found):,} files found"

        work, reappeared, revived = [], [], set()
        for path, (mtime, size, fid) in found.items():
            ex = existing.get(path)
            if ex is None:
                work.append((path, mtime, size, fid, None))
            elif abs(ex[1] - mtime) > 0.001 or ex[2] != size:
                work.append((path, mtime, size, fid, ex[0]))
                if ex[3]:
                    revived.add(ex[0])
            elif ex[3]:
                reappeared.append((fid, ex[0]))
        gone = [ex[0] for p, ex in existing.items() if p not in found and not ex[3]]

        move_candidates, was_missing = {}, set()
        if work:
            for s in range(0, len(gone), 900):
                chunk = gone[s:s + 900]
                m2 = ",".join("?" * len(chunk))
                for iid, fp in c.execute(f"SELECT id, fp FROM images WHERE id IN ({m2})", chunk):
                    if fp:
                        move_candidates.setdefault(fp, iid)
            for iid, fp in c.execute("SELECT id, fp FROM images WHERE missing=1 AND fp IS NOT NULL"):
                if fp not in move_candidates:
                    move_candidates[fp] = iid
                    was_missing.add(iid)

        if reappeared:
            with db.write_lock:
                c.executemany("UPDATE images SET missing=0, folder_id=? WHERE id=?", reappeared)
                c.commit()
            self.generation += 1

        st.update(phase="reading metadata", total=len(work), done=0)

        def progress(n):
            st["done"] = n
            st["message"] = f"{n:,} / {len(work):,} new or changed"

        counts, moved_ids = self._ingest(work, move_candidates, progress=progress,
                                         was_missing=was_missing, revived=revived)
        gone = [g for g in gone if g not in moved_ids]
        self._forget(gone)
        for f in folders:
            self.initial.discard(f["id"])

        msg = (f"{len(found):,} images · {counts['added']:,} new · {counts['updated']:,} updated · "
               f"{counts['moved']:,} moved · {len(gone):,} removed · {time.time() - t0:.1f}s")
        st.update(running=False, phase="idle", message=msg, finished=time.time())
        self.generation += 1
        return counts

    # -------------------------------------------------------------- path scans
    def scan_paths(self, paths):
        """Index individual files reported by the folder watcher."""
        db = self.db
        c = db.conn()
        roots = self._roots()
        work, reappeared, revived = [], [], set()
        for p in paths:
            p = os.path.abspath(p)
            name = os.path.basename(p)
            if name.startswith(".") or os.path.splitext(name)[1].lower() not in IMAGE_EXTS:
                continue
            if any(p.startswith(s + os.sep) for s in self.skip):
                continue
            if any(part.startswith(".") for part in p.split(os.sep)[1:-1]):
                continue
            fid = self._root_for(p, roots)
            if fid is None:
                continue
            try:
                stt = os.stat(p)
            except OSError:
                continue
            if stt.st_size == 0:
                continue
            row = c.execute("SELECT id, mtime, size, missing FROM images WHERE path=?", (p,)).fetchone()
            if row and abs(row[1] - stt.st_mtime) <= 0.001 and row[2] == stt.st_size:
                if row[3]:
                    reappeared.append((fid, row[0]))
                continue
            work.append((p, stt.st_mtime, stt.st_size, fid, row[0] if row else None))
            if row and row[3]:
                revived.add(row[0])
        if reappeared:
            with db.write_lock:
                c.executemany("UPDATE images SET missing=0, folder_id=? WHERE id=?", reappeared)
                c.commit()
            self.generation += 1
        if work:
            counts, _ = self._ingest(work, {}, check_disk_moves=True, revived=revived)
            n = counts["added"]
            if n:
                self.status["message"] = f"{n} new image{'s' if n != 1 else ''} · {time.strftime('%H:%M:%S')}"

    def forget_paths(self, paths):
        c = self.db.conn()
        ids = []
        for p in paths:
            row = c.execute("SELECT id FROM images WHERE path=? AND missing=0", (os.path.abspath(p),)).fetchone()
            if row and not os.path.exists(p):
                ids.append(row[0])
        self._forget(ids)

    # --------------------------------------------------------------- folders
    def add_folder(self, path: str):
        path = os.path.abspath(os.path.expanduser(path.strip().strip('"')))
        if not os.path.isdir(path):
            raise ValueError(f"Folder not found: {path}")
        db = self.db
        for f in db.folders():
            fp = os.path.abspath(f["path"])
            if path == fp or path.startswith(fp.rstrip(os.sep) + os.sep):
                raise ValueError(f"Already in the library (inside {fp})")
        with db.write_lock:
            c = db.conn()
            cur = c.execute("INSERT INTO folders(path, added) VALUES(?, ?)", (path, time.time()))
            fid = cur.lastrowid
            for f in db.folders():
                fp = os.path.abspath(f["path"])
                if f["id"] != fid and fp.startswith(path.rstrip(os.sep) + os.sep):
                    c.execute("UPDATE images SET folder_id=? WHERE folder_id=?", (fid, f["id"]))
                    c.execute("DELETE FROM folders WHERE id=?", (f["id"],))
            c.commit()
        self.initial.add(fid)
        self.generation += 1
        self.request([fid])
        return fid

    def remove_folder(self, fid: int):
        db = self.db
        with db.write_lock:
            c = db.conn()
            ids = [r[0] for r in c.execute(
                "SELECT id FROM images WHERE folder_id=? AND NOT (fav=1 OR status<>0 OR "
                "EXISTS(SELECT 1 FROM image_projects ip WHERE ip.image_id=images.id))", (fid,))]
            c.execute("UPDATE images SET missing=1 WHERE folder_id=?", (fid,))
            c.executemany("DELETE FROM images WHERE id=?", [(i,) for i in ids])
            c.executemany("DELETE FROM search WHERE rowid=?", [(i,) for i in ids])
            c.execute("DELETE FROM folders WHERE id=?", (fid,))
            c.commit()
        for i in ids:
            self.thumbs.invalidate(i)
        self.generation += 1
