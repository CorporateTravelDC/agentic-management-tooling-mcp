"""Adapters: read an organisation's existing notes into one Record shape. Each one is optional and read-only.

| Adapter | Reads | Module |
|---|---|---|
| markdown | a folder of Markdown files with YAML front matter (the default) | markdown.py |
| obsidian | an Obsidian vault: front matter, tags, [[wikilinks]], inline `key:: value` fields | obsidian.py |
| csv_register | one CSV register (a decision log, a policy register) | csv_register.py |
| export_json | a folder of JSON exports, mapped by a small mapping file | export_json.py |
| rdf_export | a Turtle export of another system's reviews and contributions, mapped by a mapping file | rdf_export.py |

Every adapter returns Records. No adapter writes to its source. The mapping table of each one is in README.md.
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, field

KNOWN_ADAPTERS = ("markdown", "obsidian", "csv_register", "export_json", "rdf_export")

# Other names for the canonical front-matter keys (lower case). The left side is what a source may say.
ALIASES = {
    "creator": "author", "authors": "author", "owner": "author",
    "date": "created", "created_at": "created", "submitted_at": "created",
    "updated": "modified", "updated_at": "modified",
    "subject": "domain", "subjects": "domain", "status": "lifecycle", "state": "lifecycle",
    "type": "genre", "access": "sensitivity", "classification": "sensitivity",
    "derived-from": "derived_from", "derivedfrom": "derived_from", "decided-by": "decided_by",
    "issued": "published", "lang": "language", "council": "review",
    "entities": "entity",
}
REF_KEYS = ("supersedes", "derived_from", "review", "decided_by", "author", "team")
_WIKI_RE = re.compile(r"^\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]$")


@dataclass
class Record:
    """One note, file or register row, in the canonical shape that validate.py and kg.py read."""
    id: str                         # stable within its adapter: a vault-relative path, a row id, a record id
    kind: str                       # document, contribution, decision, publication (review and check: reviews.py)
    fields: dict                    # canonical front-matter keys -> str or list of str
    adapter: str
    location: str                   # where it came from, for reports (a relative path or "file:row"), never content
    links: list = field(default_factory=list)      # (relation, target id or name)
    aliases: list = field(default_factory=list)    # other names that a link may use for this record


def strip_wikilink(v):
    if isinstance(v, list):
        return [strip_wikilink(x) for x in v]
    if isinstance(v, str):
        m = _WIKI_RE.match(v.strip())
        return m.group(1).strip() if m else v
    return v


def canonical(fields: dict) -> dict:
    """Lower-case keys, apply ALIASES, keep the first value for a key, strip [[ ]] from reference values."""
    out: dict = {}
    for k, v in fields.items():
        key = str(k).strip().lower().replace(" ", "_")
        key = ALIASES.get(key, key)
        if key in out and out[key] not in (None, "", []):
            continue
        if isinstance(v, bool) or isinstance(v, int):
            v = str(v)
        out[key] = strip_wikilink(v) if key in REF_KEYS else v
    return out


def infer_kind(fields: dict) -> str:
    """The record kind: an explicit `kind`, else from the genre and the keys present."""
    k = str(fields.get("kind") or "").strip().lower()
    if k in ("document", "contribution", "decision", "publication"):
        return k
    genre = fields.get("genre")
    genres = [str(g).lower() for g in (genre if isinstance(genre, list) else [genre]) if g]
    if any(g.replace(" ", "-") in ("decision-record", "decision") for g in genres) or fields.get("decided_by"):
        return "decision"
    if fields.get("published"):
        return "publication"
    if fields.get("review"):
        return "contribution"
    return "document"


def get_adapter(name: str):
    if name not in KNOWN_ADAPTERS:
        raise ValueError(f"unknown adapter {name!r}; known: {', '.join(KNOWN_ADAPTERS)}")
    return importlib.import_module(f"{__name__}.{name}")


def enabled(cfg, only=None) -> list[tuple[str, dict]]:
    out = []
    for name, opts in (cfg.adapters or {}).items():
        opts = opts or {}
        if only and name not in only:
            continue
        if not only and not opts.get("enabled", False):
            continue
        out.append((name, opts))
    return out


def load_records(cfg, only=None, with_reviews: bool = True) -> list[Record]:
    """Every record from every enabled adapter (or only the named ones), plus the review records."""
    from .. import reviews as rv
    records: list[Record] = []
    review_data = []
    for name, opts in enabled(cfg, only):
        mod = get_adapter(name)
        path = cfg.resolve(opts.get("path"))
        if path is None or not path.exists():
            raise FileNotFoundError(f"adapter {name}: path {opts.get('path')!r} not found")
        records += mod.read(path, opts, cfg)
        if hasattr(mod, "read_reviews"):
            review_data += mod.read_reviews(path, opts, cfg)
    if with_reviews:
        folder = cfg.storage_path("reviews", "reviews/")
        if folder.is_dir():
            review_data += rv.read_folder(folder)
        records += rv.review_records(review_data)
    return records


def load_reviews(cfg, only=None) -> list:
    from .. import reviews as rv
    out = []
    for name, opts in enabled(cfg, only):
        mod = get_adapter(name)
        if hasattr(mod, "read_reviews"):
            out += mod.read_reviews(cfg.resolve(opts.get("path")), opts, cfg)
    folder = cfg.storage_path("reviews", "reviews/")
    if folder.is_dir():
        out += rv.read_folder(folder)
    return out
