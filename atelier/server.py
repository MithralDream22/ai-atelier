"""HTTP server + JSON API (standard library only)."""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import string
import subprocess
import sys
import threading
import time
import uuid
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import search as searchmod
from .db import STATUSES, Database, NoteConflict

APP_NAME = "AI Atelier"
APP_HOST = "ai-atelier.localhost"     # used for the app window so it gets its own window class / app id
from . import __version__ as VERSION  # noqa: E402
STATIC = os.environ.get("ATELIER_STATIC") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
SORTS = {
    "new": "i.mtime DESC, i.id DESC",
    "old": "i.mtime ASC, i.id ASC",
    "name": "i.name COLLATE NOCASE ASC, i.id ASC",
    "name_desc": "i.name COLLATE NOCASE DESC, i.id DESC",
    "folder": "i.dir COLLATE NOCASE ASC, i.name COLLATE NOCASE ASC",
    "tagged": "IFNULL(i.tagged, 0) DESC, i.mtime DESC",
    "pixels": "(IFNULL(i.width,0) * IFNULL(i.height,0)) DESC, i.mtime DESC",
    "seed": "i.seed ASC, i.mtime DESC",
    "model": "IFNULL(i.model, '') = '' ASC, i.model COLLATE NOCASE ASC, i.mtime DESC",
}
# Rejected images that "Delete rejected" removes: not a favorite and in no project
REJECTED_LOOSE = ("i.missing = 0 AND i.status = 4 AND i.fav = 0 AND NOT EXISTS "
                  "(SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id)")
PROJECT_COLORS = ["#e879f9", "#60a5fa", "#34d399", "#fbbf24", "#f87171", "#a78bfa",
                  "#22d3ee", "#fb923c", "#a3e635", "#f472b6"]


class App:
    def __init__(self, db: Database, scanner, thumbs, data_dir: str):
        self.db, self.scanner, self.thumbs, self.data_dir = db, scanner, thumbs, data_dir
        self.port = 0
        self.check_host = True
        self.tag_gen = 0
        self.watcher = None
        self.main_project = None          # never persisted: always off at start-up
        self.gimp_cmd = ""                # custom command (--gimp); empty = find GIMP automatically
        self.last_seen = 0.0              # last time a browser tab polled
        self.bye_at = 0.0
        self.quit_event = threading.Event()
        from .breadboard_import import BreadboardImporter
        self.importer = BreadboardImporter(self)
        from .link import Link
        self.link = Link(self)
        scanner.on_new = self.link.on_new_images

    # ------------------------------------------------------------ Atelier Link (companion apps)
    def link_info(self):
        return {
            "app": APP_NAME, "version": VERSION, "link": 1,
            "statuses": [dict(code=s[0], key=s[1], label=s[2], color=s[4]) for s in STATUSES],
            "projects": self.db.projects(),
            "folders": [f["path"] for f in self.db.folders()],
            "main_project": self.main_project,
            "notes_sig": self.db.notes_signature(),
        }

    def _link_project_id(self, ref, name=None, create=False):
        """A project by uuid or id; with create, an unknown one is made (from name, keeping the uuid)."""
        ref = str(ref or "").strip()
        row = self.db.conn().execute("SELECT id FROM projects WHERE uuid=? OR id=?",
                                     (ref, int(ref) if ref.isdigit() else -1)).fetchone() if ref else None
        if row:
            return row[0]
        if create and (name or "").strip():
            pid = self.project_create(name.strip(), None, ref if ref and not ref.isdigit() else None)
            self.tag_gen += 1
            return pid
        return None

    def link_note(self, nid):
        n = self.db.note_get(nid)
        if n:
            row = self.db.conn().execute("SELECT uuid FROM projects WHERE id=?", (n["project_id"],)).fetchone()
            n["project_uuid"] = row[0] if row else None
        return n

    def link_notes(self, q):
        pid = self._link_project_id(q.get("project"))
        if pid is None:
            raise NotFound("project not found")
        return {"notes": [dict(id=n["id"], title=n["title"], excerpt=n["snippet"], pinned=n["pinned"],
                               created=n["created"], updated=n["updated"])
                          for n in self.db.notes_list(pid, q.get("q", ""))]}

    def link_note_create(self, b):
        pid = self._link_project_id(b.get("project"), b.get("name"), create=True)
        if pid is None:
            raise NotFound("project not found")
        return self.link_note(self.db.note_create(pid, b.get("title") or "", b.get("body") or ""))

    def link_images(self, q):
        """Images by project / status / favourite / search, newest first, paged."""
        from .link import status_code
        sub = {k: q[k] for k in ("q", "fav", "dir") if q.get(k)}
        clauses, args = self.where(sub)
        if q.get("path"):
            clauses.append("i.path = ?")
            args.append(os.path.abspath(q["path"]))
        pj = (q.get("project") or "").strip()
        if pj == "none":
            clauses.append("NOT EXISTS (SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id)")
        elif pj:
            row = self.db.conn().execute("SELECT id FROM projects WHERE uuid=? OR id=?",
                                         (pj, int(pj) if pj.isdigit() else -1)).fetchone()
            clauses.append("EXISTS (SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id "
                           "AND ip.project_id = ?)")
            args.append(row[0] if row else -1)
        codes = [status_code(x) for x in (q.get("status") or "").split(",") if x.strip()]
        codes = [c for c in codes if c is not None]
        if codes:
            clauses.append(f"i.status IN ({','.join('?' * len(codes))})")
            args += codes
        order = SORTS.get(q.get("sort", "new"), SORTS["new"])
        limit = max(1, min(int(q.get("limit") or 200), 2000))
        offset = max(0, int(q.get("offset") or 0))
        c = self.db.conn()
        where = " AND ".join(clauses)
        total = c.execute(f"SELECT COUNT(*) FROM images i WHERE {where}", args).fetchone()[0]
        rows = c.execute(f"SELECT i.id, i.name, i.path, i.width, i.height, i.status, i.fav, i.mtime "
                         f"FROM images i WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                         [*args, limit, offset]).fetchall()
        pmap = self.db.image_projects([r[0] for r in rows])
        from .link import STATUS_KEY
        return {"total": total, "offset": offset, "images": [
            dict(id=r[0], name=r[1], path=r[2], width=r[3], height=r[4], status=STATUS_KEY.get(r[5], "none"),
                 fav=bool(r[6]), mtime=r[7], projects=pmap.get(r[0], [])) for r in rows]}

    def link_tag(self, b):
        """Tag files by path. Files not indexed yet get their tags once the scanner finds them."""
        tags = {k: b.get(k) for k in ("status", "fav", "projects") if b.get(k) is not None}
        paths = [os.path.abspath(p) for p in (b.get("paths") or ([b["path"]] if b.get("path") else []))]
        if not paths:
            raise ValueError("No paths given")
        c = self.db.conn()
        roots = self.scanner._roots()
        applied, pending, outside = [], [], []
        for path in paths:
            row = c.execute("SELECT id FROM images WHERE path=? AND missing=0", (path,)).fetchone()
            if row:
                applied.append(row[0])
            elif self.scanner._root_for(path, roots) is None:
                outside.append(path)
            else:
                self.link.remember(path, tags)
                pending.append(path)
        pids = self.link.apply(applied, tags, create=b.get("create", True)) if applied else []
        if pending:
            if tags.get("projects") and b.get("create", True):
                self.link.resolve_projects(tags["projects"], True)   # create them now, so lists show them
            self.scanner.request_paths(pending)
        return {"ok": True, "applied": len(applied), "pending": len(pending), "outside": outside,
                "projects": pids}

    # ------------------------------------------------------------ queries
    def where(self, q):
        clauses, args = ["i.missing = 0"], []
        if q.get("fav") == "1":
            clauses.append("i.fav = 1")
        st = q.get("status", "")
        if st == "unsorted":
            clauses.append("i.status = 0")
        elif st.isdigit():
            clauses.append("i.status = ?")
            args.append(int(st))
        elif q.get("hide_rejected") == "1":
            clauses.append("i.status <> 4")
        pj = q.get("project", "")
        if pj == "none":
            clauses.append("NOT EXISTS (SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id)")
        elif pj.isdigit():
            clauses.append("EXISTS (SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id "
                           "AND ip.project_id = ?)")
            args.append(int(pj))
        m = q.get("model")
        if m == "none":
            clauses.append("IFNULL(i.model, '') = ''")
        elif m:
            clauses.append("i.model = ?")
            args.append(m)
        d = q.get("dir", "")
        if d:
            if q.get("recursive", "1") == "1":
                pre = d if d.endswith(os.sep) else d + os.sep
                clauses.append("(i.dir = ? OR (i.dir >= ? AND i.dir < ?))")
                args += [d, pre, pre[:-1] + chr(ord(os.sep) + 1)]
            else:
                clauses.append("i.dir = ?")
                args.append(d)
        sc, sa = searchmod.build(q.get("q", ""), self.db.trigram)
        return clauses + sc, args + sa

    def list_images(self, q):
        clauses, args = self.where(q)
        sort = q.get("sort", "new")
        if sort == "random":
            seed = int(q.get("seed", "1") or 1) % 2147483647
            order = f"((i.id * 1103515245 + {seed}) % 2147483647)"
        else:
            order = SORTS.get(sort, SORTS["new"])
        t0 = time.time()
        rows = self.db.conn().execute(
            f"SELECT i.id, CAST(i.mtime AS INTEGER), i.fav + 2 * i.status FROM images i "
            f"WHERE {' AND '.join(clauses)} ORDER BY {order}", args).fetchall()
        ids = [r[0] for r in rows]
        return {
            "ids": ids,
            "v": [r[1] for r in rows],
            "s": [r[2] for r in rows],
            "projects": {str(k): v for k, v in self.db.image_projects().items()},
            "ms": round((time.time() - t0) * 1000),
        }

    def image_detail(self, iid):
        c = self.db.conn()
        row = c.execute("SELECT id, path, dir, name, mtime, size, width, height, fav, status, "
                        "meta, folder_id FROM images WHERE id=?", (iid,)).fetchone()
        if not row:
            return None
        meta = self.db.unpack_meta(row[10]) or {}
        return {
            "id": row[0], "path": row[1], "dir": row[2], "name": row[3], "mtime": row[4],
            "size": row[5], "width": row[6], "height": row[7], "fav": row[8], "status": row[9],
            "record": meta.get("r"), "raw": meta.get("raw") or {}, "error": meta.get("error"),
            "projects": [r[0] for r in c.execute(
                "SELECT project_id FROM image_projects WHERE image_id=?", (iid,))],
        }

    def paths_for(self, ids):
        c = self.db.conn()
        out = []
        for s in range(0, len(ids), 900):
            chunk = [int(i) for i in ids[s:s + 900]]
            out += c.execute(f"SELECT id, path FROM images WHERE id IN ({','.join('?' * len(chunk))})",
                             chunk).fetchall()
        return out

    def library(self):
        return {
            "folders": self.db.folders(),
            "projects": self.db.projects(),
            "counts": self.db.counts(),
            "dirs": self.db.dirs(),
            "models": self.db.models(),
        }

    def rejected_summary(self):
        c = self.db.conn()
        total = c.execute("SELECT COUNT(*) FROM images i WHERE i.missing=0 AND i.status=4").fetchone()[0]
        n, size = c.execute(f"SELECT COUNT(*), IFNULL(SUM(i.size), 0) FROM images i WHERE {REJECTED_LOOSE}").fetchone()
        fav = c.execute("SELECT COUNT(*) FROM images i WHERE i.missing=0 AND i.status=4 AND i.fav=1").fetchone()[0]
        proj = c.execute("SELECT COUNT(*) FROM images i WHERE i.missing=0 AND i.status=4 AND EXISTS "
                         "(SELECT 1 FROM image_projects ip WHERE ip.image_id = i.id)").fetchone()[0]
        return {"rejected": total, "delete": n, "bytes": size, "kept": total - n, "kept_fav": fav, "kept_project": proj}

    def delete_rejected(self):
        """Moves every rejected image that isn't a favorite and isn't in a project to the trash."""
        ids = [r[0] for r in self.db.conn().execute(f"SELECT i.id FROM images i WHERE {REJECTED_LOOSE}")]
        return self.trash(ids) if ids else 0

    def set_main_project(self, pid):
        if pid is not None:
            row = self.db.conn().execute("SELECT archived FROM projects WHERE id=?", (pid,)).fetchone()
            if not row:
                raise ValueError("Project not found")
            if row[0]:
                raise ValueError("Archived projects can't be the main project")
        self.main_project = pid
        self.scanner.auto_project = pid

    def state(self):
        self.last_seen = time.time()
        w = self.watcher
        return {
            "app": APP_NAME,
            "version": VERSION,
            "main_project": self.main_project,
            "auto": self.scanner.auto_log,
            "watching": bool(w and w.active),
            "watch_error": w.error if w else None,
            "generation": self.scanner.generation,
            "tag_gen": self.tag_gen,
            "scan": self.scanner.status,
            "thumbs": self.thumbs.progress,
            "import": self.importer.status,
            "sep": os.sep,
            "statuses": [dict(code=s[0], key=s[1], label=s[2], key_hint=s[3], color=s[4])
                         for s in STATUSES],
            "trigram": self.db.trigram,
            "notes_sig": self.db.notes_signature(),
            "platform": "android" if IS_ANDROID else sys.platform,
        }

    # ------------------------------------------------------------ actions
    def fs_list(self, path):
        if not path:
            if os.name == "nt":
                drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
                return {"path": "", "parent": None,
                        "dirs": [{"name": d, "path": d} for d in drives], "images": 0}
            path = ANDROID_STORAGE if IS_ANDROID else os.path.expanduser("~")
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        dirs, images = [], 0
        try:
            with os.scandir(path) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir():
                            dirs.append({"name": e.name, "path": e.path})
                        elif os.path.splitext(e.name)[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
                            images += 1
                    except OSError:
                        pass
        except PermissionError:
            pass
        dirs.sort(key=lambda d: d["name"].lower())
        parent = os.path.dirname(path)
        if parent == path:
            parent = "" if os.name == "nt" else None
        return {"path": path, "parent": parent, "dirs": dirs, "images": images}

    def reveal(self, path, select=True):
        if sys.platform.startswith("win"):
            if select:
                subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path] if select else ["open", path])
        elif select:
            reveal_linux(path)
        else:
            subprocess.Popen(["xdg-open", path], env=clean_env(), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def export(self, ids, dest, move=False):
        dest = os.path.abspath(os.path.expanduser(dest))
        os.makedirs(dest, exist_ok=True)
        n = 0
        for _iid, src in self.paths_for(ids):
            if not os.path.exists(src):
                continue
            base, ext = os.path.splitext(os.path.basename(src))
            target = os.path.join(dest, base + ext)
            k = 1
            while os.path.exists(target):
                if os.path.abspath(src) == os.path.abspath(target):
                    break
                target = os.path.join(dest, f"{base} ({k}){ext}")
                k += 1
            if os.path.abspath(src) == os.path.abspath(target):
                continue
            if move:
                shutil.move(src, target)
            else:
                shutil.copy2(src, target)
            n += 1
        if move:
            self.scanner.request(None)
        return n

    def trash(self, ids):
        if IS_ANDROID:
            send2trash = android_trash
        else:
            try:
                from send2trash import send2trash
            except ImportError:
                raise ValueError("Install the 'send2trash' package to enable moving files to the trash.")
        done = []
        for iid, path in self.paths_for(ids):
            try:
                if os.path.exists(path):
                    send2trash(path)
                done.append(iid)
            except Exception:
                pass
        with self.db.write_lock:
            c = self.db.conn()
            c.executemany("DELETE FROM images WHERE id=?", [(i,) for i in done])
            c.executemany("DELETE FROM search WHERE rowid=?", [(i,) for i in done])
            c.executemany("DELETE FROM image_projects WHERE image_id=?", [(i,) for i in done])
            c.commit()
        for i in done:
            self.thumbs.invalidate(i)
        self.scanner.generation += 1
        return len(done)

    def project_create(self, name, color=None, project_uuid=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("Project name is empty")
        with self.db.write_lock:
            c = self.db.conn()
            row = c.execute("SELECT id FROM projects WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            if row:
                return row[0]
            if not color:
                n = c.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
                color = PROJECT_COLORS[n % len(PROJECT_COLORS)]
            if project_uuid and c.execute("SELECT 1 FROM projects WHERE uuid=?", (project_uuid,)).fetchone():
                project_uuid = None         # never two projects with one uuid
            cur = c.execute("INSERT INTO projects(name, color, created, archived, uuid) VALUES(?,?,?,0,?)",
                            (name, color, time.time(), project_uuid or str(uuid.uuid4())))
            c.commit()
            return cur.lastrowid


IS_ANDROID = bool(os.environ.get("ATELIER_ANDROID")) or hasattr(sys, "getandroidapilevel")
ANDROID_STORAGE = "/storage/emulated/0"
ANDROID_TRASH = ANDROID_STORAGE + "/AI Atelier Trash"


def android_trash(path):
    """Android has no trash for files: move them into a visible "AI Atelier Trash" folder."""
    os.makedirs(ANDROID_TRASH, exist_ok=True)
    base, ext = os.path.splitext(os.path.basename(path))
    target, n = os.path.join(ANDROID_TRASH, base + ext), 1
    while os.path.exists(target):
        n += 1
        target = os.path.join(ANDROID_TRASH, f"{base} ({n}){ext}")
    shutil.move(path, target)


class NotFound(Exception):
    """Answered as 404."""


def clean_env():
    """Environment for launching desktop programs (no AppImage/Python leftovers)."""
    env = dict(os.environ)
    for k in ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE"):
        env.pop(k, None)
    return env


def _default_file_manager(env):
    """Desktop id of the default handler for folders, e.g. 'org.kde.dolphin.desktop'."""
    if not shutil.which("xdg-mime"):
        return ""
    try:
        r = subprocess.run(["xdg-mime", "query", "default", "inode/directory"], env=env,
                           capture_output=True, timeout=4)
        return r.stdout.decode(errors="replace").strip().lower()
    except Exception:
        return ""


# ---------------------------------------------------------------- bringing a window to the front on KDE
# On Wayland a program may only raise another program's window if it hands over an
# "activation token", which only the focused window can get. Our server has no window,
# so Dolphin would open the folder in its existing window but stay hidden behind the
# browser (KDE bug 479491). A short KWin script may activate any window, so we ask KWin
# itself to bring Dolphin forward. This works on X11 too and does nothing outside KDE.

_KWIN_SCRIPT = r"""
(function () {
    var folder = %(folder)s, base = %(base)s;
    var wins = (typeof workspace.windowList === "function") ? workspace.windowList() : workspace.clientList();
    var match = null, last = null;
    for (var i = 0; i < wins.length; i++) {
        var w = wins[i];
        if (String(w.resourceClass || "").toLowerCase().indexOf(%(cls)s) < 0) continue;
        last = w;                                   // stacking order: the last one is the topmost
        var cap = String(w.caption || "").toLowerCase();
        if ((base && cap.indexOf(base) === 0) || (folder && cap.indexOf(folder) >= 0)) match = w;
    }
    var w = match || last;
    if (!w) return;
    if (w.minimized) w.minimized = false;
    if (typeof workspace.windowList === "function") workspace.activeWindow = w;   // KWin 6
    else workspace.activeClient = w;                                              // KWin 5
})();
"""


def _dbus(dest, path, method, *args, timeout=4):
    """Call a session D-Bus method with whichever command-line tool is installed.
    Returns the printed reply, or None if the call failed."""
    iface, _, name = method.rpartition(".")
    tools = []
    if shutil.which("dbus-send"):
        tools.append(["dbus-send", "--session", "--print-reply", f"--dest={dest}", path, method,
                      *[(f"int32:{a}" if isinstance(a, int) else f"string:{a}") for a in args]])
    if shutil.which("gdbus"):
        tools.append(["gdbus", "call", "--session", "--dest", dest, "--object-path", path,
                      "--method", method, *[str(a) for a in args]])
    for q in ("qdbus6", "qdbus", "qdbus-qt5"):
        if shutil.which(q):
            tools.append([q, dest, path, method, *[str(a) for a in args]])
            break
    for cmd in tools:
        try:
            r = subprocess.run(cmd, env=clean_env(), timeout=timeout, capture_output=True, text=True)
            if r.returncode == 0:
                return r.stdout
        except Exception:
            pass
    return None


def kwin_raise(window_class, folder="", tag="app"):
    """Bring the topmost window whose class contains `window_class` to the front, preferring
    one whose title names `folder`. Returns True if KWin ran the script."""
    import json
    import re
    import tempfile
    folder = os.path.abspath(folder).rstrip(os.sep) if folder else ""
    script = _KWIN_SCRIPT % {"folder": json.dumps(folder.lower()), "cls": json.dumps(window_class.lower()),
                             "base": json.dumps(os.path.basename(folder).lower())}
    fd, path = tempfile.mkstemp(prefix=f"{tag}-raise-", suffix=".js")
    with os.fdopen(fd, "w") as f:
        f.write(script)
    name = os.path.basename(path)[:-3]
    try:
        out = _dbus("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", path, name)
        nums = re.findall(r"-?\d+", out or "")
        if not nums or int(nums[-1]) < 0:
            return False
        sid = int(nums[-1])
        ran = (_dbus("org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script.run") is not None   # KWin 6
               or _dbus("org.kde.KWin", f"/{sid}", "org.kde.kwin.Script.run") is not None)                 # KWin 5
        if not ran:
            ran = _dbus("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.start") is not None
        if ran:
            time.sleep(1.0)        # KWin reads the file in the background; unloading too early cancels it
        return ran
    finally:
        _dbus("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", name)
        try:
            os.remove(path)
        except OSError:
            pass


def _raise_later(window_class, folder, tag, delays=(0.6, 0.8)):
    """Raise once Dolphin has switched to the folder (~0.6 s), and again ~2.4 s later for a slow start."""
    import threading

    def run():
        for d in delays:
            time.sleep(d)
            try:
                kwin_raise(window_class, folder, tag)
            except Exception:
                pass
    threading.Thread(target=run, daemon=True).start()


def _show_in_dolphin(path, launch, tag):
    """Hand the file to the running Dolphin (a tab in the existing window, or the tab that
    already shows the folder, with the file selected), the way KDE's own 'open folder'
    does, then bring that window to the front."""
    subprocess.Popen(["dolphin", "--select", path], **launch)
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"):
        _raise_later("dolphin", os.path.dirname(os.path.abspath(path)), tag)
    return "dolphin"


def reveal_linux(path):
    """Open the file manager with the file selected.

    Dolphin reuses its running window (see _show_in_dolphin). Other file managers get
    the freedesktop FileManager1 D-Bus interface, then their own --select flags.
    """
    import pathlib
    env = clean_env()
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    launch = dict(start_new_session=True, **quiet)
    fm = _default_file_manager(env)
    kde = "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if shutil.which("dolphin") and ("dolphin" in fm or (kde and not fm)):
        return _show_in_dolphin(path, launch, "ai-atelier")
    direct = {"nautilus": ["nautilus", "--select", path], "nemo": ["nemo", path],
              "caja": ["caja", "--select", path]}
    for name, cmd in direct.items():
        if name in fm and shutil.which(name):
            subprocess.Popen(cmd, **launch)
            return name
    uri = pathlib.Path(path).absolute().as_uri()
    calls = []
    if shutil.which("gdbus"):
        calls.append(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                      "--object-path", "/org/freedesktop/FileManager1",
                      "--method", "org.freedesktop.FileManager1.ShowItems", f"['{uri}']", ""])
    if shutil.which("dbus-send"):
        calls.append(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                      "--type=method_call", "/org/freedesktop/FileManager1",
                      "org.freedesktop.FileManager1.ShowItems", f"array:string:{uri}", "string:"])
    for cmd in calls:
        try:
            if subprocess.run(cmd, timeout=8, **quiet).returncode == 0:
                return "dbus"
        except Exception:
            pass
    if shutil.which("dolphin"):
        return _show_in_dolphin(path, launch, "ai-atelier")
    for name, args in (("nautilus", ["--select", path]),
                       ("caja", ["--select", path]), ("nemo", [path]), ("thunar", [os.path.dirname(path)]),
                       ("pcmanfm-qt", [os.path.dirname(path)])):
        if shutil.which(name):
            subprocess.Popen([name, *args], **launch)
            return name
    subprocess.Popen(["xdg-open", os.path.dirname(path)], **launch)
    return "xdg-open"


def gimp_command(custom=""):
    """The command that starts GIMP, as a list, or None if GIMP wasn't found."""
    if custom.strip():
        import shlex
        return shlex.split(custom)
    for name in ("gimp", "gimp-3.0", "gimp-2.10", "gimp-3", "gimp-2.99"):
        p = shutil.which(name)
        if p:
            return [p]
    if shutil.which("flatpak"):
        try:
            if subprocess.run(["flatpak", "info", "org.gimp.GIMP"], env=clean_env(), timeout=5,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                return ["flatpak", "run", "org.gimp.GIMP"]
        except Exception:
            pass
    if sys.platform.startswith("win"):
        import glob
        for base in (os.environ.get("PROGRAMFILES", ""), os.environ.get("LOCALAPPDATA", "") + r"\Programs"):
            hits = sorted(glob.glob(os.path.join(base, "GIMP*", "bin", "gimp-*.exe")), reverse=True)
            if hits:
                return [hits[0]]
    if sys.platform == "darwin" and os.path.exists("/Applications/GIMP.app"):
        return ["open", "-a", "GIMP"]
    return None


def open_in_gimp(path, custom=""):
    """Open a file in GIMP; falls back to the default app when GIMP isn't found."""
    cmd = gimp_command(custom)
    if not cmd:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path], env=clean_env(), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "default app"
    subprocess.Popen([*cmd, path], env=clean_env(), start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "gimp"


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "AIAtelier"

        def log_message(self, fmt, *args):
            pass

        # ------------------------------------------------------- helpers
        def _host_ok(self):
            if not app.check_host:
                return True
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            # *.localhost always resolves to this computer, so it is as safe as "localhost"
            return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")

        def send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, path, ctype=None, cache=None):
            try:
                size = os.path.getsize(path)
                f = open(path, "rb")
            except OSError:
                return self.send_error_json(404, "not found")
            with f:
                self.send_response(200)
                self.send_header("Content-Type", ctype or mimetypes.guess_type(path)[0]
                                 or "application/octet-stream")
                self.send_header("Content-Length", str(size))
                if cache:
                    self.send_header("Cache-Control", cache)
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 256 * 1024)

        def send_error_json(self, code, msg):
            self.send_json({"error": msg}, code)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))

        # ------------------------------------------------------- routing
        def do_GET(self):
            try:
                if not self._host_ok():
                    return self.send_error_json(403, f"forbidden host: {self.headers.get('Host')} — AI Atelier only answers on localhost addresses")
                u = urlparse(self.path)
                q = {k: v[-1] for k, v in parse_qs(u.query).items()}
                p = u.path
                if p.startswith("/api/link/"):
                    return self.link_get(p[10:], q)
                if p == "/" or p == "/index.html":
                    return self.send_file(os.path.join(STATIC, "index.html"),
                                          "text/html; charset=utf-8", "no-cache")
                if p.startswith("/static/"):
                    rel = os.path.normpath(unquote(p[len("/static/"):]))
                    if rel.startswith("..") or os.path.isabs(rel):
                        return self.send_error_json(404, "not found")
                    return self.send_file(os.path.join(STATIC, rel), None, "no-cache")
                if p.startswith("/thumb/"):
                    iid = int(p[7:])
                    row = app.db.conn().execute("SELECT path FROM images WHERE id=?", (iid,)).fetchone()
                    if not row:
                        return self.send_error_json(404, "not found")
                    tp = app.thumbs.get(iid, row[0])
                    if not tp:
                        return self.send_error_json(404, "thumbnail failed")
                    return self.send_file(tp, app.thumbs.mime, "max-age=31536000, immutable")
                if p.startswith("/file/"):
                    iid = int(p[6:].split("/")[0])
                    row = app.db.conn().execute("SELECT path FROM images WHERE id=?", (iid,)).fetchone()
                    if not row:
                        return self.send_error_json(404, "not found")
                    return self.send_file(row[0], None, "max-age=86400")
                if p == "/api/state":
                    return self.send_json(app.state())
                if p == "/api/library":
                    return self.send_json(app.library())
                if p == "/api/images":
                    return self.send_json(app.list_images(q))
                if p.startswith("/api/image/"):
                    d = app.image_detail(int(p[11:]))
                    return self.send_json(d) if d else self.send_error_json(404, "not found")
                if p == "/api/import/breadboard":
                    from .breadboard_import import DEFAULT_STORE, read_store
                    path = os.path.expanduser(q.get("path") or DEFAULT_STORE)
                    n = len(read_store(path)) if os.path.isdir(path) else 0
                    return self.send_json({"path": path, "exists": os.path.isdir(path), "tagged": n})
                if p == "/api/fs":
                    return self.send_json(app.fs_list(q.get("path", "")))
                if p.startswith("/api/projects/") and p.endswith("/notes"):
                    return self.send_json(app.db.notes_list(int(p.split("/")[3]), q.get("q", "")))
                if p.startswith("/api/projects/") and p.endswith("/stats"):
                    return self.send_json(app.db.project_stats(int(p.split("/")[3])))
                if p.startswith("/api/notes/"):
                    n = app.db.note_get(int(p[11:]))
                    return self.send_json(n) if n else self.send_error_json(404, "not found")
                return self.send_error_json(404, "not found")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except NotFound as e:
                self._safe_err(404, str(e))
            except ValueError as e:
                self._safe_err(400, str(e))
            except Exception as e:
                traceback.print_exc()
                try:
                    app.db.conn().rollback()   # never leave a write transaction open
                except Exception:
                    pass
                self._safe_err(500, str(e))

        def do_POST(self):
            try:
                if not self._host_ok():
                    return self.send_error_json(403, f"forbidden host: {self.headers.get('Host')} — AI Atelier only answers on localhost addresses")
                p = urlparse(self.path).path
                if p == "/api/bye":
                    self.rfile.read(int(self.headers.get("Content-Length") or 0))   # drain the beacon body           # sent by navigator.sendBeacon on page close
                    app.bye_at = time.time()
                    return self.send_json({"ok": True})
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    return self.send_error_json(415, "json required")
                b = self.body()
                if p.startswith("/api/link/"):
                    return self.link_post(p[10:], b)
                if p == "/api/send":
                    to = b.get("app") or ""
                    if to not in SEND_APPS:
                        raise ValueError("Unknown app")
                    rows = app.paths_for(b.get("ids") or [])
                    items = [{"id": i, "name": os.path.basename(path), "path": path} for i, path in rows if os.path.exists(path)]
                    if not items:
                        raise ValueError("The file is missing")
                    app.link.send(to, items)
                    return self.send_json({"ok": True, "n": len(items), "connected": app.link.connected(to)})
                if p == "/api/tag":
                    st = b.get("status")
                    n = app.db.apply_tags(b.get("ids") or [], fav=b.get("fav"),
                                          status=st, add_projects=b.get("add") or [],
                                          remove_projects=b.get("remove") or [])
                    app.tag_gen += 1
                    return self.send_json({"ok": True, "n": n})
                if p == "/api/folders/add":
                    fid = app.scanner.add_folder(b.get("path", ""))
                    if app.watcher:
                        app.watcher.sync()
                    return self.send_json({"ok": True, "id": fid})
                if p == "/api/folders/remove":
                    app.scanner.remove_folder(int(b["id"]))
                    if app.watcher:
                        app.watcher.sync()
                    return self.send_json({"ok": True})
                if p == "/api/main-project":
                    pid = b.get("id")
                    app.set_main_project(None if pid in (None, "", 0) else int(pid))
                    return self.send_json({"ok": True, "main_project": app.main_project})
                if p == "/api/notes/create":
                    nid = app.db.note_create(int(b["project_id"]), b.get("title", ""), b.get("body", ""))
                    return self.send_json({"ok": True, "id": nid})
                if p == "/api/notes/update":
                    try:
                        updated = app.db.note_update(int(b["id"]), b.get("title"), b.get("body"), b.get("pinned"),
                                                     b.get("base_updated"), bool(b.get("force")))
                    except NoteConflict as e:
                        return self.send_json({"error": "conflict", "note": e.current}, 409)
                    return self.send_json({"ok": True, "updated": updated})
                if p == "/api/gimp":
                    rows = app.paths_for([b["id"]])
                    if not rows or not os.path.exists(rows[0][1]):
                        raise ValueError("The file is missing")
                    used = open_in_gimp(rows[0][1], app.gimp_cmd)
                    return self.send_json({"ok": True, "used": used})
                if p == "/api/notes/delete":
                    app.db.note_delete(int(b["id"]))
                    return self.send_json({"ok": True})
                if p == "/api/quit":
                    self.send_json({"ok": True})
                    app.quit_event.set()
                    return
                if p == "/api/scan":
                    fid = b.get("folder_id")
                    app.scanner.request(None if fid is None else [int(fid)])
                    return self.send_json({"ok": True})
                if p == "/api/projects/create":
                    pid = app.project_create(b.get("name"), b.get("color"))
                    app.tag_gen += 1
                    return self.send_json({"ok": True, "id": pid})
                if p == "/api/projects/update":
                    with app.db.write_lock:
                        c = app.db.conn()
                        if b.get("name"):
                            c.execute("UPDATE projects SET name=? WHERE id=?",
                                      (b["name"].strip(), int(b["id"])))
                        if b.get("color"):
                            c.execute("UPDATE projects SET color=? WHERE id=?",
                                      (b["color"], int(b["id"])))
                        if b.get("archived") is not None:
                            c.execute("UPDATE projects SET archived=? WHERE id=?",
                                      (1 if b["archived"] else 0, int(b["id"])))
                            if b["archived"] and app.main_project == int(b["id"]):
                                app.set_main_project(None)
                        c.commit()
                    app.tag_gen += 1
                    return self.send_json({"ok": True})
                if p == "/api/projects/delete":
                    with app.db.write_lock:
                        c = app.db.conn()
                        c.execute("DELETE FROM image_projects WHERE project_id=?", (int(b["id"]),))
                        c.execute("DELETE FROM notes WHERE project_id=?", (int(b["id"]),))
                        c.execute("DELETE FROM projects WHERE id=?", (int(b["id"]),))
                        c.commit()
                    if app.main_project == int(b["id"]):
                        app.set_main_project(None)
                    app.tag_gen += 1
                    return self.send_json({"ok": True})
                if p in ("/api/reveal", "/api/open"):
                    rows = app.paths_for([b["id"]])
                    if rows:
                        app.reveal(rows[0][1], select=(p == "/api/reveal"))
                    return self.send_json({"ok": bool(rows)})
                if p == "/api/export":
                    n = app.export(b.get("ids") or [], b.get("dest", ""), bool(b.get("move")))
                    return self.send_json({"ok": True, "n": n})
                if p == "/api/import/breadboard":
                    n = app.importer.start(b.get("path") or None)
                    return self.send_json({"ok": True, "tagged": n})
                if p == "/api/trash/rejected":
                    if b.get("dry_run"):
                        return self.send_json(app.rejected_summary())
                    n = app.delete_rejected()
                    return self.send_json({"ok": True, "n": n})
                if p == "/api/trash":
                    n = app.trash(b.get("ids") or [])
                    return self.send_json({"ok": True, "n": n})
                return self.send_error_json(404, "not found")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except NotFound as e:
                self._safe_err(404, str(e))
            except ValueError as e:
                self._safe_err(400, str(e))
            except Exception as e:
                traceback.print_exc()
                try:
                    app.db.conn().rollback()   # never leave a write transaction open
                except Exception:
                    pass
                self._safe_err(500, str(e))

        # ------------------------------------------------------- Atelier Link
        def link_get(self, p, q):
            if not app.link.authorized(self.headers):
                return self.send_error_json(401, "missing or wrong X-Atelier-Token (see link.json)")
            if p == "info":
                return self.send_json(app.link_info())
            if p == "images":
                return self.send_json(app.link_images(q))
            if p == "notes":
                return self.send_json(app.link_notes(q))
            if p == "notes/signature":
                return self.send_json({"sig": app.db.notes_signature()})
            if p == "outbox":
                return self.send_json({"images": app.link.take_outbox(q.get("app") or "")})
            if p.startswith("note/"):
                n = app.link_note(int(p[5:]))
                return self.send_json(n) if n else self.send_error_json(404, "note not found (deleted?)")
            if p.startswith("image/"):
                d = app.image_detail(int(p[6:]))
                return self.send_json(d) if d else self.send_error_json(404, "not found")
            if p.startswith("thumb/") or p.startswith("file/"):
                kind, iid = p.split("/", 1)
                row = app.db.conn().execute("SELECT path FROM images WHERE id=?", (int(iid),)).fetchone()
                if not row:
                    return self.send_error_json(404, "not found")
                if kind == "file":
                    return self.send_file(row[0], None, "no-cache")
                tp = app.thumbs.get(int(iid), row[0])
                return self.send_file(tp, app.thumbs.mime, "max-age=86400") if tp else self.send_error_json(404, "thumbnail failed")
            return self.send_error_json(404, "not found")

        def link_post(self, p, b):
            if not app.link.authorized(self.headers):
                return self.send_error_json(401, "missing or wrong X-Atelier-Token (see link.json)")
            if p == "tag":
                return self.send_json(app.link_tag(b))
            if p == "projects/create":
                pid = app.project_create(b.get("name"), b.get("color"), b.get("uuid"))
                app.tag_gen += 1
                return self.send_json({"ok": True, "id": pid, "projects": app.db.projects()})
            if p == "folders/add":
                fid = app.scanner.add_folder(b.get("path", ""))
                if app.watcher:
                    app.watcher.sync()
                return self.send_json({"ok": True, "id": fid})
            if p == "notes/create":
                return self.send_json(app.link_note_create(b))
            if p in ("notes/update", "notes/delete"):
                nid = int(b["id"])
                if not app.db.note_get(nid):
                    return self.send_error_json(404, "note not found (deleted?)")
                if p == "notes/delete":
                    app.db.note_delete(nid)
                    return self.send_json({"ok": True})
                try:
                    updated = app.db.note_update(nid, b.get("title"), b.get("body"), b.get("pinned"),
                                                 b.get("base_updated"), bool(b.get("force")))
                except NoteConflict as e:
                    return self.send_json({"error": "conflict", "note": app.link_note(e.current["id"])}, 409)
                return self.send_json({"ok": True, "updated": updated})
            return self.send_error_json(404, "not found")

        def _safe_err(self, code, msg):
            try:
                self.send_error_json(code, msg)
            except Exception:
                pass

    return Handler


SEND_APPS = {"dreamweaver": "NAI Dreamweaver Studio"}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def serve(app: App, host: str, port: int):
    httpd = Server((host, port), make_handler(app))
    app.port = httpd.server_address[1]
    app.check_host = host in ("127.0.0.1", "localhost", "::1")
    return httpd
