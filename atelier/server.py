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
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import search as searchmod
from .db import STATUSES, Database

APP_NAME = "AI Atelier"
APP_HOST = "ai-atelier.localhost"     # used for the app window so it gets its own window class / app id
from . import __version__ as VERSION  # noqa: E402
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
SORTS = {
    "new": "i.mtime DESC, i.id DESC",
    "old": "i.mtime ASC, i.id ASC",
    "name": "i.name COLLATE NOCASE ASC, i.id ASC",
    "name_desc": "i.name COLLATE NOCASE DESC, i.id DESC",
    "folder": "i.dir COLLATE NOCASE ASC, i.name COLLATE NOCASE ASC",
    "tagged": "IFNULL(i.tagged, 0) DESC, i.mtime DESC",
    "pixels": "(IFNULL(i.width,0) * IFNULL(i.height,0)) DESC, i.mtime DESC",
    "seed": "i.seed ASC, i.mtime DESC",
}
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
        self.last_seen = 0.0              # last time a browser tab polled
        self.bye_at = 0.0
        self.quit_event = threading.Event()
        from .breadboard_import import BreadboardImporter
        self.importer = BreadboardImporter(self)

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
        }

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
            "platform": sys.platform,
        }

    # ------------------------------------------------------------ actions
    def fs_list(self, path):
        if not path:
            if os.name == "nt":
                drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
                return {"path": "", "parent": None,
                        "dirs": [{"name": d, "path": d} for d in drives], "images": 0}
            path = os.path.expanduser("~")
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

    def project_create(self, name, color=None):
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
            cur = c.execute("INSERT INTO projects(name, color, created, archived) VALUES(?,?,?,0)",
                            (name, color, time.time()))
            c.commit()
            return cur.lastrowid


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


def reveal_linux(path):
    """Open the file manager with the file selected.

    Dolphin gets `--new-window --select`: when Dolphin is already running, both its
    D-Bus ShowItems handler and a plain `--select` can fail to show or select the
    file (KDE bugs 467978 / 479491); a new window always works. Other file managers
    use the freedesktop FileManager1 D-Bus interface, then their own --select flags.
    """
    import pathlib
    env = clean_env()
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    launch = dict(start_new_session=True, **quiet)
    fm = _default_file_manager(env)
    kde = "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if shutil.which("dolphin") and ("dolphin" in fm or (kde and not fm)):
        subprocess.Popen(["dolphin", "--new-window", "--select", path], **launch)
        return "dolphin"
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
    for name, args in (("dolphin", ["--new-window", "--select", path]), ("nautilus", ["--select", path]),
                       ("caja", ["--select", path]), ("nemo", [path]), ("thunar", [os.path.dirname(path)]),
                       ("pcmanfm-qt", [os.path.dirname(path)])):
        if shutil.which(name):
            subprocess.Popen([name, *args], **launch)
            return name
    subprocess.Popen(["xdg-open", os.path.dirname(path)], **launch)
    return "xdg-open"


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
                    return self.send_file(tp, "image/webp", "max-age=31536000, immutable")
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
                if p == "/api/bye":           # sent by navigator.sendBeacon on page close
                    app.bye_at = time.time()
                    return self.send_json({"ok": True})
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    return self.send_error_json(415, "json required")
                b = self.body()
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
                    app.db.note_update(int(b["id"]), b.get("title"), b.get("body"), b.get("pinned"))
                    return self.send_json({"ok": True, "updated": time.time()})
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
                if p == "/api/trash":
                    n = app.trash(b.get("ids") or [])
                    return self.send_json({"ok": True, "n": n})
                return self.send_error_json(404, "not found")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except ValueError as e:
                self._safe_err(400, str(e))
            except Exception as e:
                traceback.print_exc()
                try:
                    app.db.conn().rollback()   # never leave a write transaction open
                except Exception:
                    pass
                self._safe_err(500, str(e))

        def _safe_err(self, code, msg):
            try:
                self.send_error_json(code, msg)
            except Exception:
                pass

    return Handler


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
