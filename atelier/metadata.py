"""Image metadata extraction.

Reads generation metadata without decoding pixel data wherever possible:

* PNG text chunks (tEXt / iTXt / zTXt) are read by walking the chunk list and
  seeking past image data, so a 10 MB PNG costs a few kilobytes of I/O.
* NovelAI "stealth" metadata (gzip JSON hidden in the alpha channel's least
  significant bits) is only decoded when a PNG has an alpha channel but no
  readable text metadata (e.g. after a site stripped the text chunks).
* JPEG / WebP: EXIF UserComment / ImageDescription and comment markers.

Parsers: NovelAI (V1-V5, incl. V4+ character prompts, positions, per-character
negatives, vibe transfer, character/director reference), Automatic1111 / Forge,
ComfyUI, InvokeAI.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import struct
import zlib

PNG_SIG = b"\x89PNG\r\n\x1a\n"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
HEAD_BYTES = 65536

# translate table: byte -> ASCII '0' / '1' of its least significant bit
_LSB_ASCII = bytes(48 + (i & 1) for i in range(256))


class MetadataError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Low-level readers
# --------------------------------------------------------------------------- #

def _decode_text(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("latin-1")


def _parse_text_chunk(ctype: bytes, data: bytes):
    try:
        if ctype == b"tEXt":
            k, v = data.split(b"\0", 1)
            return _decode_text(k), _decode_text(v)
        if ctype == b"zTXt":
            k, rest = data.split(b"\0", 1)
            return _decode_text(k), _decode_text(zlib.decompress(rest[1:]))
        if ctype == b"iTXt":
            k, rest = data.split(b"\0", 1)
            comp_flag, _method = rest[0], rest[1]
            rest = rest[2:]
            _lang, rest = rest.split(b"\0", 1)
            _tkey, text = rest.split(b"\0", 1)
            if comp_flag:
                text = zlib.decompress(text)
            return _decode_text(k), text.decode("utf-8", "replace")
    except Exception:
        return None
    return None


def _scan_tail_for_text(f, size: int, texts: dict):
    """Text chunks may legally follow the image data. Instead of walking
    hundreds of IDAT chunk headers, look at the tail and validate by CRC."""
    tail_len = min(size, 1 << 20)
    f.seek(size - tail_len)
    buf = f.read(tail_len)
    for ctype in (b"tEXt", b"iTXt", b"zTXt"):
        start = 0
        while True:
            i = buf.find(ctype, start)
            if i < 0:
                break
            start = i + 4
            if i < 4:
                continue
            (length,) = struct.unpack(">I", buf[i - 4:i])
            end = i + 4 + length
            if end + 4 > len(buf):
                continue
            data = buf[i + 4:end]
            (crc,) = struct.unpack(">I", buf[end:end + 4])
            if zlib.crc32(ctype + data) & 0xFFFFFFFF != crc:
                continue
            kv = _parse_text_chunk(ctype, data)
            if kv:
                texts.setdefault(kv[0], kv[1])


def read_png(path: str, size: int):
    """Return (texts, width, height, has_alpha, fingerprint)."""
    texts: dict[str, str] = {}
    width = height = 0
    has_alpha = False
    with open(path, "rb") as f:
        head = f.read(HEAD_BYTES)
        fp = hashlib.sha1(str(size).encode() + head).hexdigest()[:24]
        if head[:8] != PNG_SIG:
            raise MetadataError("not a png")
        f.seek(8)
        seen_idat = False
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            length, ctype = struct.unpack(">I4s", hdr)
            if ctype == b"IHDR":
                data = f.read(length)
                f.seek(4, 1)
                width, height = struct.unpack(">II", data[:8])
                color_type = data[9]
                has_alpha = color_type in (4, 6)
            elif ctype in (b"tEXt", b"iTXt", b"zTXt"):
                if length > 64 * 1024 * 1024:
                    break
                data = f.read(length)
                f.seek(4, 1)
                kv = _parse_text_chunk(ctype, data)
                if kv:
                    texts.setdefault(kv[0], kv[1])
            elif ctype == b"tRNS":
                has_alpha = True
                f.seek(length + 4, 1)
            elif ctype == b"IDAT":
                seen_idat = True
                break
            elif ctype == b"IEND":
                break
            else:
                f.seek(length + 4, 1)
        if seen_idat and not texts:
            _scan_tail_for_text(f, size, texts)
    return texts, width, height, has_alpha, fp


def read_stealth(path: str):
    """Decode NovelAI / stealth-pnginfo data from alpha channel LSBs.
    Bits are read column by column, most significant bit first."""
    from PIL import Image

    with Image.open(path) as im:
        if im.mode not in ("RGBA", "LA"):
            if "transparency" not in im.info:
                return None
            im = im.convert("RGBA")
        alpha = im.getchannel("A")
        w, h = alpha.size
        # quick probe: the first 152 bits live in the first column(s)
        cols_needed = (152 + h - 1) // h
        probe = alpha.crop((0, 0, min(w, cols_needed), h)).transpose(
            Image.Transpose.TRANSPOSE).tobytes()
        bits = probe[:152].translate(_LSB_ASCII)
        if len(bits) < 152:
            return None
        head = int(bits, 2).to_bytes(19, "big")
        magic = head[:15]
        if magic not in (b"stealth_pngcomp", b"stealth_pnginfo"):
            return None
        nbits = int.from_bytes(head[15:19], "big")
        if nbits <= 0 or nbits > w * h - 152:
            return None
        cols = (152 + nbits + h - 1) // h
        data = alpha.crop((0, 0, min(w, cols), h)).transpose(
            Image.Transpose.TRANSPOSE).tobytes()
    bits = data[152:152 + nbits].translate(_LSB_ASCII)
    nbytes = nbits // 8
    payload = int(bits[: nbytes * 8], 2).to_bytes(nbytes, "big")
    if magic == b"stealth_pngcomp":
        payload = gzip.decompress(payload)
    text = payload.decode("utf-8", "replace")
    try:
        obj = json.loads(text)
    except Exception:
        return {"parameters": text}
    if isinstance(obj, dict):
        return {k: (v if isinstance(v, str) else json.dumps(v)) for k, v in obj.items()}
    return {"parameters": text}


def _decode_user_comment(raw) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw
    b = bytes(raw)
    if b.startswith(b"UNICODE\0"):
        b = b[8:]
        if not b:
            return None
        enc = "utf-16-be" if b[0] == 0 else "utf-16-le"
        return b.decode(enc, "replace").rstrip("\0")
    if b.startswith(b"ASCII\0\0\0") or b.startswith(b"\0\0\0\0\0\0\0\0"):
        b = b[8:]
    return _decode_text(b).rstrip("\0")


def read_other(path: str, size: int):
    """JPEG / WebP. Returns (texts, width, height, has_alpha, fingerprint)."""
    from PIL import Image

    texts: dict[str, str] = {}
    with open(path, "rb") as f:
        head = f.read(HEAD_BYTES)
    fp = hashlib.sha1(str(size).encode() + head).hexdigest()[:24]
    with Image.open(path) as im:
        width, height = im.size
        try:
            exif = im.getexif()
            uc = None
            try:
                uc = exif.get_ifd(0x8769).get(0x9286)
            except Exception:
                pass
            uc = _decode_user_comment(uc)
            if uc:
                texts["UserComment"] = uc
            desc = exif.get(0x010E)
            if desc:
                texts["ImageDescription"] = _decode_user_comment(desc)
            make = exif.get(0x010F)
            if isinstance(make, str) and make.strip().startswith("{"):
                texts["Make"] = make
        except Exception:
            pass
        com = im.info.get("comment")
        if com:
            texts["comment"] = _decode_text(com) if isinstance(com, bytes) else str(com)
        for k in ("parameters", "prompt", "workflow", "Comment", "Description"):
            v = im.info.get(k)
            if isinstance(v, (str, bytes)):
                texts[k] = _decode_text(v) if isinstance(v, bytes) else v
    return texts, width, height, False, fp


# --------------------------------------------------------------------------- #
# Format parsers -> normalized record
# --------------------------------------------------------------------------- #

def _empty_record():
    return {
        "source": None,        # novelai | a1111 | comfyui | invokeai | None
        "software": None,
        "model": None,
        "prompt": "",
        "negative": "",
        "chars": [],          # [{prompt, negative, x, y}]
        "use_coords": None,
        "seed": None,
        "steps": None,
        "scale": None,
        "sampler": None,
        "scheduler": None,
        "request_type": None,
        "settings": [],        # [[label, value], ...] extra display rows
    }


def _num(v, typ=float):
    try:
        if v is None or v == "":
            return None
        return typ(v)
    except (TypeError, ValueError):
        try:
            return typ(float(v))
        except Exception:
            return None


def _try_json(s):
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s.startswith("{"):
        return None
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


_HASH_SUFFIX = re.compile(r"\s+[0-9A-Fa-f]{8}$")


def parse_novelai(texts: dict, c: dict):
    r = _empty_record()
    r["source"] = "novelai"
    r["software"] = texts.get("Software") or "NovelAI"
    src = texts.get("Source") or ""
    r["model"] = c.get("model_name") or (_HASH_SUFFIX.sub("", src) if src else None)

    v4p = c.get("v4_prompt") if isinstance(c.get("v4_prompt"), dict) else {}
    v4n = c.get("v4_negative_prompt") if isinstance(c.get("v4_negative_prompt"), dict) else {}
    capp = v4p.get("caption") or {}
    capn = v4n.get("caption") or {}

    r["prompt"] = (capp.get("base_caption") or c.get("prompt")
                   or texts.get("Description") or "").strip()
    r["negative"] = (capn.get("base_caption") or c.get("uc") or "").strip()

    pos_chars = capp.get("char_captions") or []
    neg_chars = capn.get("char_captions") or []
    for i, cc in enumerate(pos_chars):
        if not isinstance(cc, dict):
            continue
        centers = cc.get("centers") or []
        x = y = None
        if centers and isinstance(centers[0], dict):
            x, y = _num(centers[0].get("x")), _num(centers[0].get("y"))
        neg = ""
        if i < len(neg_chars) and isinstance(neg_chars[i], dict):
            neg = (neg_chars[i].get("char_caption") or "").strip()
        r["chars"].append({
            "prompt": (cc.get("char_caption") or "").strip(),
            "negative": neg, "x": x, "y": y,
        })
    if pos_chars:
        r["use_coords"] = bool(v4p.get("use_coords"))

    r["seed"] = _num(c.get("seed"), int)
    r["steps"] = _num(c.get("steps"), int)
    r["scale"] = _num(c.get("scale"))
    r["sampler"] = c.get("sampler")
    r["scheduler"] = c.get("noise_schedule")
    r["request_type"] = c.get("request_type")

    s = r["settings"]

    def add(label, val):
        if val is None or val == "" or val == []:
            return
        if isinstance(val, float):
            val = f"{val:g}"
        s.append([label, str(val)])

    add("Prompt guidance rescale", _num(c.get("cfg_rescale")))
    if c.get("uncond_scale") not in (None, 0, 0.0, 1, 1.0):
        add("Undesired content strength", _num(c.get("uncond_scale")))
    if c.get("skip_cfg_above_sigma") is not None:
        add("Variety+", "on")
    if c.get("quality_boost"):
        add("Quality boost", "on")
    if c.get("sm"):
        add("SMEA", "DYN" if c.get("sm_dyn") else "on")
    if c.get("dynamic_thresholding"):
        add("Decrisp", "on")
    if pos_chars:
        add("AI's choice positions", "off" if v4p.get("use_coords") else "on")
    # img2img / inpaint
    add("Img2img strength", _num(c.get("strength")))
    add("Img2img noise", _num(c.get("noise")))
    # vibe transfer
    vibes = c.get("reference_strength_multiple") or []
    if isinstance(vibes, list) and vibes:
        add("Vibe transfer", f"{len(vibes)} image(s), strength "
            + ", ".join(f"{_num(v) or 0:g}" for v in vibes))
        infos = c.get("reference_information_extracted_multiple") or []
        if isinstance(infos, list) and infos:
            add("Vibe info extracted", ", ".join(f"{_num(v) or 0:g}" for v in infos))
    # character / director reference
    drefs = c.get("director_reference_descriptions")
    if isinstance(drefs, list) and drefs:
        kinds = []
        for d in drefs:
            cap = (d or {}).get("caption") if isinstance(d, dict) else None
            kinds.append((cap or {}).get("base_caption") if isinstance(cap, dict) else str(d))
        strengths = c.get("director_reference_strengths") or []
        txt = ", ".join(k or "?" for k in kinds)
        if strengths:
            txt += " · strength " + ", ".join(f"{_num(v) or 0:g}" for v in strengths)
        add("Character reference", txt)
    gen_time = _num(texts.get("Generation time"))
    if gen_time:
        add("Generation time", f"{gen_time:.2f}s")
    if c.get("model_hash"):
        add("Model hash", c.get("model_hash"))
    return r


_A1111_KV = re.compile(r'\s*([\w \-/\.]+?):\s*("(?:\\.|[^"\\])*"|[^,]*)(?:,|$)')


def parse_a1111(text: str):
    r = _empty_record()
    r["source"] = "a1111"
    lines = text.strip().split("\n")
    params_line = ""
    if lines and re.match(r"^\s*Steps:\s*\d", lines[-1]):
        params_line = lines.pop()
    prompt_lines, neg_lines, in_neg = [], [], False
    for ln in lines:
        if ln.startswith("Negative prompt:"):
            in_neg = True
            ln = ln[len("Negative prompt:"):].lstrip()
        (neg_lines if in_neg else prompt_lines).append(ln)
    r["prompt"] = "\n".join(prompt_lines).strip()
    r["negative"] = "\n".join(neg_lines).strip()
    kv = {}
    for m in _A1111_KV.finditer(params_line):
        k, v = m.group(1).strip(), m.group(2).strip()
        if v.startswith('"') and v.endswith('"'):
            v = v[1:-1]
        if k:
            kv[k] = v
    r["seed"] = _num(kv.pop("Seed", None), int)
    r["steps"] = _num(kv.pop("Steps", None), int)
    r["scale"] = _num(kv.pop("CFG scale", None))
    r["sampler"] = kv.pop("Sampler", None)
    r["scheduler"] = kv.pop("Schedule type", None)
    r["model"] = kv.pop("Model", None)
    r["software"] = kv.get("Version") and f"A1111/Forge {kv.get('Version')}" or "Automatic1111"
    for k, v in kv.items():
        if len(v) < 200:
            r["settings"].append([k, v])
    return r


def _comfy_text(nodes, ref, depth=0):
    """Follow a link [node_id, slot] back to a text string."""
    if depth > 12:
        return ""
    if isinstance(ref, str):
        return ref
    if not (isinstance(ref, list) and ref):
        return ""
    node = nodes.get(str(ref[0]))
    if not isinstance(node, dict):
        return ""
    inputs = node.get("inputs") or {}
    for key in ("text", "text_g", "prompt", "string", "value", "text_positive", "positive"):
        if key in inputs:
            v = inputs[key]
            out = v if isinstance(v, str) else _comfy_text(nodes, v, depth + 1)
            if out:
                return out
    for key in ("conditioning", "conditioning_1", "conditioning_to", "clip_l"):
        if key in inputs:
            out = _comfy_text(nodes, inputs[key], depth + 1)
            if out:
                return out
    return ""


def parse_comfy(texts: dict):
    nodes = _try_json(texts.get("prompt") or "")
    if not nodes:
        return None
    r = _empty_record()
    r["source"] = "comfyui"
    r["software"] = "ComfyUI"
    sampler = None
    for node in nodes.values():
        if isinstance(node, dict) and "sampler" in str(node.get("class_type", "")).lower() \
                and "positive" in (node.get("inputs") or {}):
            sampler = node
            break
    texts_found = []
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        inp = node.get("inputs") or {}
        ct = str(node.get("class_type", ""))
        if "ckpt_name" in inp and not r["model"] and isinstance(inp["ckpt_name"], str):
            r["model"] = os.path.splitext(os.path.basename(inp["ckpt_name"]))[0]
        if "unet_name" in inp and not r["model"] and isinstance(inp["unet_name"], str):
            r["model"] = os.path.splitext(os.path.basename(inp["unet_name"]))[0]
        if "TextEncode" in ct and isinstance(inp.get("text"), str):
            texts_found.append(inp["text"])
    if sampler:
        inp = sampler.get("inputs") or {}
        r["prompt"] = _comfy_text(nodes, inp.get("positive")).strip()
        r["negative"] = _comfy_text(nodes, inp.get("negative")).strip()
        r["seed"] = _num(inp.get("seed", inp.get("noise_seed")), int)
        r["steps"] = _num(inp.get("steps"), int)
        r["scale"] = _num(inp.get("cfg"))
        r["sampler"] = inp.get("sampler_name") if isinstance(inp.get("sampler_name"), str) else None
        r["scheduler"] = inp.get("scheduler") if isinstance(inp.get("scheduler"), str) else None
    if not r["prompt"] and texts_found:
        r["prompt"] = texts_found[0].strip()
        if len(texts_found) > 1:
            r["negative"] = texts_found[1].strip()
    return r


def parse_invoke(meta: dict):
    r = _empty_record()
    r["source"] = "invokeai"
    r["software"] = "InvokeAI"
    r["prompt"] = str(meta.get("positive_prompt") or "").strip()
    r["negative"] = str(meta.get("negative_prompt") or "").strip()
    r["seed"] = _num(meta.get("seed"), int)
    r["steps"] = _num(meta.get("steps"), int)
    r["scale"] = _num(meta.get("cfg_scale"))
    r["scheduler"] = meta.get("scheduler")
    model = meta.get("model")
    r["model"] = model.get("name") if isinstance(model, dict) else model
    return r


def parse_texts(texts: dict):
    """Pick the best parser for a set of text fields."""
    # NovelAI (Comment JSON)
    for key in ("Comment", "UserComment", "comment", "ImageDescription"):
        c = _try_json(texts.get(key))
        if c and ("prompt" in c or "v4_prompt" in c or "uc" in c) and (
                "steps" in c or "sampler" in c or "seed" in c):
            return parse_novelai(texts, c)
    if "invokeai_metadata" in texts:
        m = _try_json(texts["invokeai_metadata"])
        if m:
            return parse_invoke(m)
    if "prompt" in texts and _try_json(texts.get("prompt")):
        r = parse_comfy(texts)
        if r:
            return r
    for key in ("parameters", "UserComment", "comment", "ImageDescription"):
        t = texts.get(key)
        if isinstance(t, str) and t.strip() and not t.strip().startswith("{"):
            return parse_a1111(t)
    # NovelAI image whose Comment was dropped but Description kept
    if texts.get("Software", "").startswith("NovelAI") and texts.get("Description"):
        r = _empty_record()
        r["source"] = "novelai"
        r["software"] = texts["Software"]
        r["prompt"] = texts["Description"]
        return r
    return None


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #

def extract(path: str, size: int | None = None):
    """Return dict with width, height, fp, record (normalized or None), raw texts."""
    if size is None:
        size = os.path.getsize(path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        try:
            texts, w, h, alpha, fp = read_png(path, size)
        except MetadataError:
            texts, w, h, alpha, fp = read_other(path, size)
    else:
        texts, w, h, alpha, fp = read_other(path, size)
    record = parse_texts(texts) if texts else None
    stealth = False
    if record is None and alpha and ext == ".png":
        try:
            st = read_stealth(path)
        except Exception:
            st = None
        if st:
            texts = {**texts, **st}
            record = parse_texts(texts)
            stealth = True
    if record is not None:
        record["stealth"] = stealth
    return {"width": w, "height": h, "fp": fp, "record": record, "raw": texts}


def search_norm(s: str) -> str:
    """Normalisation used both for indexed text and for queries."""
    if not s:
        return ""
    s = s.lower().replace("_", " ")
    return re.sub(r"\s+", " ", s)
