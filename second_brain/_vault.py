"""Shared helpers for reading a plain-Markdown vault (stdlib only).

The front matter reader understands the small subset of YAML these tools
write: `key: value`, `key: [a, b]` and `key:` followed by `- item` lines.
Anything fancier is kept as a raw string.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

WIKILINK_RE = re.compile(r"\[\[([^\]\|#]+)(?:#[^\]\|]*)?(?:\|[^\]]*)?\]\]")
SKIP_DIRS = {".obsidian", ".trash", ".git", ".stfolder"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _scalar(raw: str):
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        if raw[0] == '"':
            try:
                return json.loads(raw)
            except ValueError:
                return raw[1:-1]
        return raw[1:-1]
    return raw


def parse_front_matter(text: str) -> tuple[dict, str]:
    """Return (front_matter_dict, body). Missing or malformed front matter -> ({}, text)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    if lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        return {}, text
    meta: dict = {}
    key = None
    for line in lines[1:end]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and key is not None:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(_scalar(stripped[2:]))
            continue
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        key = k.strip()
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[key] = [_scalar(x) for x in inner.split(",")] if inner else []
        elif v == "":
            meta[key] = []
        else:
            meta[key] = _scalar(v)
    return meta, "".join(lines[end + 1:])


def as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)] if str(value).strip() else []


def iter_notes(vault: Path):
    """Yield every Markdown file under the vault, sorted, skipping app folders."""
    vault = Path(vault)
    found = []
    for root, dirs, files in os.walk(vault):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in files:
            if name.endswith(".md"):
                found.append(Path(root) / name)
    return sorted(found)


def note_id(vault: Path, path: Path) -> str:
    """Vault-relative path without the .md suffix, always with forward slashes."""
    rel = Path(path).relative_to(vault).as_posix()
    return rel[:-3] if rel.endswith(".md") else rel


def wikilinks(text: str) -> list[str]:
    return [m.group(1).strip() for m in WIKILINK_RE.finditer(text)]


def section(body: str, heading: str) -> str:
    """Text under a `## heading` up to the next heading of level 1 or 2."""
    out, inside = [], False
    for line in body.splitlines():
        m = re.match(r"^(#{1,2})\s+(.*?)\s*$", line)
        if m:
            if inside:
                break
            inside = m.group(2).strip().lower() == heading.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def load_lexicon(path) -> list[dict]:
    """Load a lexicon file: {"entities": [{"name", "subtype", "aliases"?}]}."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entities = data.get("entities", data if isinstance(data, list) else [])
    out = []
    for e in entities:
        name = str(e.get("name", "")).strip()
        if not name:
            continue
        out.append({
            "name": name,
            "subtype": str(e.get("subtype", "topic")),
            "aliases": [str(a) for a in e.get("aliases", []) if str(a).strip()],
            "description": str(e.get("description", "")),
        })
    return out


def mention_pattern(entity: dict) -> re.Pattern:
    names = sorted({entity["name"], *entity.get("aliases", [])}, key=len, reverse=True)
    alt = "|".join(re.escape(n) for n in names)
    return re.compile(rf"(?<![\w-])(?:{alt})(?![\w-])", re.IGNORECASE)


def safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", name)
    return re.sub(r"\s+", " ", cleaned).strip() or "untitled"


def atomic_write(path: Path, text: str) -> None:
    """Replace an existing file in one step (used only where an edit is intended)."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
