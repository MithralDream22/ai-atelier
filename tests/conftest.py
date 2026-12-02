import gzip
import json
import os
import sys

import pytest
from PIL import Image, PngImagePlugin

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "1girl, maid, hallway, watercolor, traditional media"
NEG = "lowres, bad quality"


def novelai_comment(seed=1234, chars=None, base=BASE):
    chars = chars if chars is not None else [
        {"char_caption": "girl, blue hair, grumpy", "centers": [{"x": 0.3, "y": 0.3}]},
        {"char_caption": "boy, blonde hair, nervous", "centers": [{"x": 0.7, "y": 0.5}]},
    ]
    return {
        "prompt": base, "steps": 28, "height": 1216, "width": 832, "scale": 5.0, "seed": seed,
        "sampler": "k_euler_ancestral", "noise_schedule": "karras", "cfg_rescale": 0.2,
        "v4_prompt": {"caption": {"base_caption": base, "char_captions": chars},
                      "use_coords": True, "use_order": True},
        "v4_negative_prompt": {"caption": {"base_caption": NEG, "char_captions": [
            {"char_caption": "smile" if i == 0 else "", "centers": c["centers"]} for i, c in enumerate(chars)]}},
        "uc": NEG, "request_type": "PromptGenerateRequest", "model_name": "NovelAI Diffusion V4.5",
    }


def save_novelai_png(path, comment, size=(64, 96), color=(120, 80, 200)):
    info = PngImagePlugin.PngInfo()
    info.add_text("Title", "NovelAI generated image")
    info.add_text("Description", comment["prompt"])
    info.add_text("Software", "NovelAI")
    info.add_text("Source", "NovelAI Diffusion V4.5 4BDE2A90")
    info.add_text("Comment", json.dumps(comment))
    Image.new("RGBA", size, color + (255,)).save(path, pnginfo=info)
    return path


def save_stealth_png(path, comment, size=(64, 96)):
    """Embed metadata the way NovelAI does: gzip JSON in the alpha channel's LSBs,
    column by column, after the magic 'stealth_pngcomp' and a 32-bit bit length."""
    payload = gzip.compress(json.dumps({"Comment": json.dumps(comment), "Software": "NovelAI"}).encode())
    data = b"stealth_pngcomp" + (len(payload) * 8).to_bytes(4, "big") + payload
    bits = "".join(f"{b:08b}" for b in data)
    w, h = size
    assert len(bits) <= w * h, "image too small for payload"
    im = Image.new("RGBA", size, (200, 150, 90, 255))
    px = im.load()
    for i, bit in enumerate(bits):
        x, y = divmod(i, h)            # column-major order
        r, g, b, a = px[x, y]
        px[x, y] = (r, g, b, (a & ~1) | int(bit))
    im.save(path)
    return path


@pytest.fixture
def lib(tmp_path):
    """A temporary library folder plus a running Database/Scanner/App."""
    from atelier.db import Database
    from atelier.scanner import Scanner
    from atelier.server import App
    from atelier.thumbs import ThumbService

    folder = tmp_path / "images"
    folder.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    db = Database(str(data / "library.db"))
    thumbs = ThumbService(str(data / "thumbs"), 128, workers=1)
    scanner = Scanner(db, thumbs, skip_dirs=[str(data)])
    app = App(db, scanner, thumbs, str(data))
    yield type("Lib", (), {"folder": folder, "db": db, "scanner": scanner, "app": app, "thumbs": thumbs})
    thumbs.shutdown()
