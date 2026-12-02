"""Search query parsing.

Syntax (terms are separated by commas, all terms must match):

    blue hair, smile            both phrases appear in the base or character prompts
    -nsfw                       exclude
    char:maid outfit            only in character prompts
    base:hallway                only in the base prompt
    neg:lowres                  in negative prompts (base + character)
    all:watercolor              anywhere: prompts, negatives and file path
    file:2024-05                in the file path / name
    model:v4.5  sampler:euler   substring of model / sampler
    seed:12345  steps:>20  scale:<=6  width:832  height:>=1216  nchars:3
    "a, b"                      quotes keep commas inside a phrase

Unknown prefixes (e.g. ``artist:zask``) are treated as normal prompt text.
"""
from __future__ import annotations

import re

from .metadata import search_norm

TEXT_FIELDS = {
    "prompt": ("base", "chars"), "p": ("base", "chars"), "pos": ("base", "chars"),
    "base": ("base",),
    "char": ("chars",), "chars": ("chars",), "character": ("chars",), "c": ("chars",),
    "neg": ("neg",), "negative": ("neg",), "uc": ("neg",), "n": ("neg",),
    "file": ("file",), "name": ("file",), "path": ("file",), "folder": ("file",),
    "all": ("base", "chars", "neg", "file"), "any": ("base", "chars", "neg", "file"),
}
LIKE_FIELDS = {"model": "model", "sampler": "sampler", "source": "source", "software": "source"}
NUM_FIELDS = {"seed": "seed", "steps": "steps", "scale": "scale", "cfg": "scale",
              "width": "width", "w": "width", "height": "height", "h": "height",
              "nchars": "nchars"}
_NUM_RE = re.compile(r"^(>=|<=|!=|>|<|=)?\s*(-?\d+(?:\.\d+)?)$")


def split_terms(q: str):
    terms, buf, quote = [], [], False
    for ch in q:
        if ch == '"':
            quote = not quote
            continue
        if ch in ",\n" and not quote:
            terms.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    terms.append("".join(buf))
    return [t.strip() for t in terms if t.strip()]


def _like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build(q: str, trigram: bool):
    """Return (clauses, args) to AND into a WHERE over images alias ``i``."""
    clauses, args = [], []
    for term in split_terms(q or ""):
        neg = False
        if term.startswith("-") and len(term) > 1:
            neg, term = True, term[1:].strip()
        field = None
        m = re.match(r"^([A-Za-z]+)\s*:\s*(.*)$", term)
        if m and (m.group(1).lower() in TEXT_FIELDS or m.group(1).lower() in LIKE_FIELDS
                  or m.group(1).lower() in NUM_FIELDS):
            field, term = m.group(1).lower(), m.group(2).strip()
        if not term:
            continue
        not_ = "NOT " if neg else ""

        if field in NUM_FIELDS:
            nm = _NUM_RE.match(term.replace(" ", ""))
            if not nm:
                continue
            op = nm.group(1) or "="
            clauses.append(f"{not_}(i.{NUM_FIELDS[field]} {op} ?)")
            args.append(float(nm.group(2)))
            continue
        if field in LIKE_FIELDS:
            clauses.append(f"{not_}(IFNULL(i.{LIKE_FIELDS[field]},'') LIKE ? ESCAPE '\\')")
            args.append(f"%{_like_escape(term)}%")
            continue

        cols = TEXT_FIELDS.get(field, ("base", "chars"))
        text = search_norm(term.replace("\\", "/"))
        if trigram and len(text) >= 3:
            phrase = '"' + text.replace('"', '""') + '"'
            colspec = "{" + " ".join(cols) + "}" if len(cols) > 1 else cols[0]
            clauses.append(f"i.id {not_}IN (SELECT rowid FROM search WHERE search MATCH ?)")
            args.append(f"{colspec} : {phrase}")
        else:
            ors = " OR ".join(f"s.{c} LIKE ? ESCAPE '\\'" for c in cols)
            clauses.append(f"i.id {not_}IN (SELECT s.rowid FROM search s WHERE {ors})")
            args += [f"%{_like_escape(text)}%"] * len(cols)
    return clauses, args
