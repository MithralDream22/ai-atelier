"""Thumbnail cache: WebP files generated on demand (visible tiles first) and
pre-generated in the background with a process pool so every CPU core helps."""
from __future__ import annotations

import multiprocessing
import os
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor


def webp_supported() -> bool:
    try:
        from PIL import features
        return bool(features.check("webp"))
    except Exception:
        return False


def make_thumb(src: str, dst: str, size: int) -> bool:
    """Runs inside a worker process. Writes WebP, or JPEG where Pillow has no WebP (Android)."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.tmp"
    with Image.open(src) as im:
        if im.format == "JPEG":
            im.draft("RGB", (size * 2, size * 2))
        if im.mode in ("I", "I;16", "I;16B", "F"):
            im = im.convert("RGB")
        im.thumbnail((size, size), Image.Resampling.BICUBIC, reducing_gap=2.0)
        if im.mode not in ("RGB", "RGBA"):
            has_a = "A" in im.mode or "transparency" in im.info
            im = im.convert("RGBA" if has_a else "RGB")
        if im.mode == "RGBA" and im.getchannel("A").getextrema()[0] == 255:
            im = im.convert("RGB")
        if dst.endswith(".jpg"):
            if im.mode == "RGBA":            # JPEG has no alpha: flatten onto the app's dark background
                bg = Image.new("RGB", im.size, (22, 23, 26))
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            im.save(tmp, "JPEG", quality=85)
        else:
            im.save(tmp, "WEBP", quality=80, method=1)
    os.replace(tmp, dst)
    return True


class ThumbService:
    def __init__(self, cache_dir: str, size: int = 384, workers: int | None = None, threads_only: bool = False):
        self.dir = cache_dir
        self.size = size
        self.workers = workers or max(1, (os.cpu_count() or 2) - 1)
        self.ext, self.mime = (".webp", "image/webp") if webp_supported() else (".jpg", "image/jpeg")
        os.makedirs(cache_dir, exist_ok=True)
        if threads_only:                      # Android: no worker processes
            self.pool = ThreadPoolExecutor(self.workers)
        else:
            try:
                self.pool = ProcessPoolExecutor(self.workers, mp_context=multiprocessing.get_context("spawn"))
                self.pool.submit(int, 0).result(timeout=60)   # make sure workers start
            except Exception:
                self.pool = ThreadPoolExecutor(self.workers)
        self.lock = threading.Lock()
        self.inflight = {}
        self.failed = set()
        self.progress = {"running": False, "done": 0, "total": 0}
        self._pregen_again = False
        self._pregen_thread = None
        self._stop = False

    def path_for(self, iid: int) -> str:
        return os.path.join(self.dir, f"{iid % 256:02x}", f"{iid}{self.ext}")

    def invalidate(self, iid: int):
        self.failed.discard(iid)
        try:
            os.remove(self.path_for(iid))
        except OSError:
            pass

    def _submit(self, iid: int, src: str):
        with self.lock:
            fut = self.inflight.get(iid)
            if fut is None:
                fut = self.pool.submit(make_thumb, src, self.path_for(iid), self.size)
                self.inflight[iid] = fut

                def done(f, iid=iid):
                    with self.lock:
                        self.inflight.pop(iid, None)
                    if f.exception() is not None:
                        self.failed.add(iid)
                fut.add_done_callback(done)
            return fut

    def get(self, iid: int, src: str):
        """Return the cached thumbnail path, generating it if needed."""
        p = self.path_for(iid)
        if os.path.exists(p):
            return p
        if iid in self.failed:
            return None
        try:
            self._submit(iid, src).result(timeout=120)
        except Exception:
            return None
        return p if os.path.exists(p) else None

    # --------------------------------------------------------- background
    def start_pregen(self, db):
        with self.lock:
            if self._pregen_thread and self._pregen_thread.is_alive():
                self._pregen_again = True
                return
            self._pregen_thread = threading.Thread(target=self._pregen, args=(db,), daemon=True)
            self._pregen_thread.start()

    def _pregen(self, db):
        while True:
            self._pregen_again = False
            rows = db.conn().execute(
                "SELECT id, path FROM images WHERE missing=0 ORDER BY mtime DESC").fetchall()
            todo = [(i, p) for i, p in rows
                    if i not in self.failed and not os.path.exists(self.path_for(i))]
            self.progress = {"running": bool(todo), "done": len(rows) - len(todo),
                             "total": len(rows)}
            sem = threading.BoundedSemaphore(self.workers * 2)
            for iid, src in todo:
                if self._stop or self._pregen_again:
                    break
                sem.acquire()
                try:
                    fut = self._submit(iid, src)
                except RuntimeError:          # pool shut down
                    return

                def release(_f):
                    sem.release()
                    self.progress["done"] += 1
                fut.add_done_callback(release)
            for _ in range(self.workers * 2):
                sem.acquire()
            self.progress["running"] = False
            if not self._pregen_again or self._stop:
                break

    def shutdown(self):
        self._stop = True
        try:
            self.pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
