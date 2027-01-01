"""SQLite storage. One connection per thread; WAL so the UI can read while a
scan is writing."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
import time
import zlib

STATUSES = [
    # code, key, label, shortcut, colour
    (0, "none", "Unsorted", "0", "#6b7280"),
    (1, "candidate", "Candidate", "1", "#f5a524"),
    (2, "pre", "Final · pre-upscale", "2", "#4f8ef7"),
    (3, "upscaled", "Final · upscaled", "3", "#22c55e"),
    (4, "rejected", "Rejected", "4", "#ef4444"),
]
STATUS_BY_KEY = {s[1]: s[0] for s in STATUSES}

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT UNIQUE NOT NULL,
  added REAL
);
CREATE TABLE IF NOT EXISTS images(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder_id INTEGER,
  path TEXT UNIQUE NOT NULL,
  dir TEXT NOT NULL,
  name TEXT NOT NULL,
  mtime REAL, size INTEGER, fp TEXT,
  width INTEGER, height INTEGER,
  source TEXT, model TEXT, sampler TEXT,
  seed INTEGER, steps INTEGER, scale REAL, nchars INTEGER DEFAULT 0,
  meta BLOB,
  fav INTEGER NOT NULL DEFAULT 0,
  status INTEGER NOT NULL DEFAULT 0,
  missing INTEGER NOT NULL DEFAULT 0,
  tagged REAL
);
CREATE INDEX IF NOT EXISTS i_mtime ON images(mtime);
CREATE INDEX IF NOT EXISTS i_dir ON images(dir);
CREATE INDEX IF NOT EXISTS i_folder ON images(folder_id);
CREATE INDEX IF NOT EXISTS i_fp ON images(fp);
CREATE INDEX IF NOT EXISTS i_status ON images(status);
CREATE INDEX IF NOT EXISTS i_seed ON images(seed);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  color TEXT,
  created REAL
);
CREATE TABLE IF NOT EXISTS image_projects(
  image_id INTEGER NOT NULL,
  project_id INTEGER NOT NULL,
  PRIMARY KEY(image_id, project_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ip_project ON image_projects(project_id, image_id);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  pinned INTEGER NOT NULL DEFAULT 0,
  created REAL,
  updated REAL
);
CREATE INDEX IF NOT EXISTS notes_project ON notes(project_id, updated);
"""


class NoteConflict(Exception):
    def __init__(self, current):
        super().__init__("note changed elsewhere")
        self.current = current


class Database:
    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        self.write_lock = threading.RLock()
        self.trigram = False
        c = self.conn()
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(projects)")}
        if "archived" not in cols:
            c.execute("ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        if "uuid" not in cols:      # stable id for companion apps (Atelier Link): survives renames
            c.execute("ALTER TABLE projects ADD COLUMN uuid TEXT")
        for (pid,) in c.execute("SELECT id FROM projects WHERE uuid IS NULL").fetchall():
            c.execute("UPDATE projects SET uuid=? WHERE id=?", (str(uuid.uuid4()), pid))
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS projects_uuid ON projects(uuid)")
        row = c.execute("SELECT sql FROM sqlite_master WHERE name='search'").fetchone()
        if row is None:
            try:
                c.execute("CREATE VIRTUAL TABLE search USING fts5("
                          "base, chars, neg, file, tokenize='trigram')")
                self.trigram = True
            except sqlite3.OperationalError:
                try:
                    c.execute("CREATE VIRTUAL TABLE search USING fts5("
                              "base, chars, neg, file)")
                except sqlite3.OperationalError:
                    c.execute("CREATE TABLE search(rowid INTEGER PRIMARY KEY, "
                              "base TEXT, chars TEXT, neg TEXT, file TEXT)")
        else:
            self.trigram = "trigram" in (row[0] or "")
        c.commit()

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("PRAGMA cache_size=-64000")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA mmap_size=268435456")
            self._local.c = c
        return c

    # ------------------------------------------------------------------ meta
    @staticmethod
    def pack_meta(obj) -> bytes:
        return zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 6)

    @staticmethod
    def unpack_meta(blob):
        if not blob:
            return None
        return json.loads(zlib.decompress(blob).decode("utf-8"))

    # --------------------------------------------------------------- folders
    def folders(self):
        return [dict(id=r[0], path=r[1]) for r in
                self.conn().execute("SELECT id, path FROM folders ORDER BY path")]

    # -------------------------------------------------------------- projects
    def projects(self):
        c = self.conn()
        counts = dict(c.execute(
            "SELECT ip.project_id, COUNT(*) FROM image_projects ip "
            "JOIN images i ON i.id = ip.image_id AND i.missing = 0 GROUP BY ip.project_id"))
        notes = dict(c.execute("SELECT project_id, COUNT(*) FROM notes GROUP BY project_id"))
        return [dict(id=r[0], name=r[1], color=r[2], archived=bool(r[3]),
                     count=counts.get(r[0], 0), notes=notes.get(r[0], 0), uuid=r[4])
                for r in c.execute("SELECT id, name, color, archived, uuid FROM projects "
                                   "ORDER BY name COLLATE NOCASE")]

    def project_stats(self, pid):
        c = self.conn()
        out = {"total": 0, "fav": 0, "status": {}}
        for st, fav, n in c.execute(
                "SELECT i.status, i.fav, COUNT(*) FROM images i JOIN image_projects ip "
                "ON ip.image_id = i.id AND ip.project_id = ? WHERE i.missing = 0 "
                "GROUP BY i.status, i.fav", (pid,)):
            out["total"] += n
            out["status"][str(st)] = out["status"].get(str(st), 0) + n
            if fav:
                out["fav"] += n
        return out

    # ----------------------------------------------------------------- notes
    def notes_list(self, pid, q=""):
        sql = ("SELECT id, title, substr(body, 1, 160), pinned, created, updated FROM notes "
               "WHERE project_id=?")
        args = [pid]
        for term in (q or "").split():
            sql += " AND (title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"
            t = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [t, t]
        sql += " ORDER BY pinned DESC, updated DESC"
        return [dict(id=r[0], title=r[1], snippet=r[2], pinned=bool(r[3]), created=r[4], updated=r[5])
                for r in self.conn().execute(sql, args)]

    def note_get(self, nid):
        r = self.conn().execute("SELECT id, project_id, title, body, pinned, created, updated "
                                "FROM notes WHERE id=?", (nid,)).fetchone()
        if not r:
            return None
        return dict(id=r[0], project_id=r[1], title=r[2], body=r[3], pinned=bool(r[4]),
                    created=r[5], updated=r[6])

    def note_create(self, pid, title="", body=""):
        now = time.time()
        with self.write_lock:
            c = self.conn()
            if not c.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise ValueError("Project not found")
            cur = c.execute("INSERT INTO notes(project_id, title, body, created, updated) "
                            "VALUES(?,?,?,?,?)", (pid, title, body, now, now))
            c.commit()
            return cur.lastrowid

    def note_update(self, nid, title=None, body=None, pinned=None, base_updated=None, force=False):
        """Save a note. Notes can also be edited by Posting Organizer, so unless force is
        set a content save only happens when the note still carries the 'updated' stamp the
        editor loaded; otherwise NoteConflict is raised with the current note."""
        content = title is not None or body is not None
        if content and not force and base_updated is not None:
            cur = self.note_get(nid)
            if cur is None:
                raise ValueError("This note no longer exists (it was deleted in the other app)")
            if abs(cur["updated"] - float(base_updated)) > 1e-6:
                raise NoteConflict(cur)
        sets, args = [], []
        if title is not None:
            sets.append("title=?"); args.append(title)
        if body is not None:
            sets.append("body=?"); args.append(body)
        if pinned is not None:
            sets.append("pinned=?"); args.append(1 if pinned else 0)
        if not sets:
            return None
        now = None
        with self.write_lock:
            c = self.conn()
            if content:
                # Every content save must get a new, larger stamp, or the other app can't tell
                # that the note changed (Windows' clock only ticks every ~15 ms).
                prev = c.execute("SELECT updated FROM notes WHERE id=?", (nid,)).fetchone()
                now = time.time()
                if prev and prev[0] is not None and now <= prev[0]:
                    now = prev[0] + 0.001
                sets.append("updated=?"); args.append(now)
            c.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id=?", [*args, nid])
            c.commit()
        return now

    def notes_signature(self):
        """Changes whenever any note is created, edited or deleted (by either app)."""
        return list(self.conn().execute("SELECT COUNT(*), IFNULL(MAX(updated), 0) FROM notes").fetchone())

    def note_delete(self, nid):
        with self.write_lock:
            c = self.conn()
            c.execute("DELETE FROM notes WHERE id=?", (nid,))
            c.commit()

    def counts(self):
        c = self.conn()
        out = {"total": 0, "fav": 0, "status": {}}
        out["total"] = c.execute("SELECT COUNT(*) FROM images WHERE missing=0").fetchone()[0]
        out["fav"] = c.execute("SELECT COUNT(*) FROM images WHERE missing=0 AND fav=1").fetchone()[0]
        for code, n in c.execute("SELECT status, COUNT(*) FROM images WHERE missing=0 GROUP BY status"):
            out["status"][str(code)] = n
        out["noproject"] = c.execute(
            "SELECT COUNT(*) FROM images i WHERE missing=0 AND NOT EXISTS "
            "(SELECT 1 FROM image_projects ip WHERE ip.image_id=i.id)").fetchone()[0]
        out["missing_tagged"] = c.execute(
            "SELECT COUNT(*) FROM images WHERE missing=1").fetchone()[0]
        return out

    def models(self):
        """[[model, count]] for the sidebar; '' = images without a model in their metadata."""
        c = self.conn()
        return [[m or "", n] for m, n in c.execute(
            "SELECT IFNULL(model, ''), COUNT(*) FROM images WHERE missing=0 "
            "GROUP BY IFNULL(model, '') ORDER BY COUNT(*) DESC")]

    def dirs(self):
        c = self.conn()
        return [[d, n] for d, n in c.execute(
            "SELECT dir, COUNT(*) FROM images WHERE missing=0 GROUP BY dir")]

    def get_setting(self, key, default=None):
        row = self.conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key, value):
        with self.write_lock:
            c = self.conn()
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
                      (key, json.dumps(value)))
            c.commit()

    # ---------------------------------------------------------------- tagging
    def apply_tags(self, ids, fav=None, status=None, add_projects=(), remove_projects=()):
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        now = time.time()
        with self.write_lock:
            c = self.conn()
            for chunk in _chunks(ids, 900):
                marks = ",".join("?" * len(chunk))
                if fav is not None:
                    c.execute(f"UPDATE images SET fav=?, tagged=? WHERE id IN ({marks})",
                              [1 if fav else 0, now, *chunk])
                if status is not None:
                    c.execute(f"UPDATE images SET status=?, tagged=? WHERE id IN ({marks})",
                              [int(status), now, *chunk])
                for pid in add_projects:
                    c.executemany("INSERT OR IGNORE INTO image_projects(image_id, project_id) VALUES(?, ?)",
                                  [(i, int(pid)) for i in chunk])
                for pid in remove_projects:
                    c.execute(f"DELETE FROM image_projects WHERE project_id=? AND image_id IN ({marks})",
                              [int(pid), *chunk])
            c.commit()
        return len(ids)

    def image_projects(self, ids=None):
        c = self.conn()
        out = {}
        if ids is None:
            rows = c.execute("SELECT image_id, project_id FROM image_projects")
        else:
            rows = []
            for chunk in _chunks(list(ids), 900):
                marks = ",".join("?" * len(chunk))
                rows += c.execute(f"SELECT image_id, project_id FROM image_projects "
                                  f"WHERE image_id IN ({marks})", chunk).fetchall()
        for iid, pid in rows:
            out.setdefault(iid, []).append(pid)
        return out


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def default_data_dir():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AI Atelier")
    if os.uname().sysname == "Darwin":
        return os.path.expanduser("~/Library/Application Support/AI Atelier")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "ai-atelier")
