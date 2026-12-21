"""Adapter `markdown`: a plain folder of Markdown files with YAML front matter (the universal default). Read-only.

It reuses the package's own readers: second_brain._vault for the front matter and the file walk, and
second_brain.graph.build_graph for the typed edges between notes. So a vault that works with graph.py works here.

| Source | Record |
|---|---|
| file path, relative, without `.md` | `id` (and `location`) |
| front matter keys | `fields`, after the key aliases in adapters/__init__.py |
| `title`, else the file name | an alias for link resolution |
| `[[wikilink]]` in the body (graph.py `links_to`) | link `references` |
| `## Provenance` lines (graph.py `derived_from`, `corrects`, `summarises`) | links of the same name |
| `entity:` in front matter (graph.py `entity`) | field `entity` |
| front-matter `supersedes`, `derived_from`, `review`, `decided_by` | links of the same name |
"""
from __future__ import annotations

from pathlib import Path

from ..._vault import as_list, iter_notes, note_id, parse_front_matter
from ... import graph as sb_graph
from . import Record, canonical, infer_kind

EDGE_RELATION = {"links_to": "references", "derived_from": "derived_from", "corrects": "corrects",
                 "summarises": "summarises"}
FIELD_LINKS = ("supersedes", "derived_from", "review", "decided_by")


def read_notes(vault: Path, adapter: str, lexicon=None):
    """(Record list, {note id: (meta, body)}) for every note in the vault."""
    vault = Path(vault).resolve()
    g = sb_graph.build_graph(vault, lexicon)
    out, raw = [], {}
    by_id: dict[str, Record] = {}
    for path in iter_notes(vault):
        meta, body = parse_front_matter(path.read_text(encoding="utf-8", errors="replace"))
        nid = note_id(vault, path)
        fields = canonical(meta)
        rec = Record(id=nid, kind=infer_kind(fields), fields=fields, adapter=adapter, location=nid + ".md",
                     aliases=[path.stem] + ([str(fields["title"])] if fields.get("title") else []))
        for key in FIELD_LINKS:
            for target in as_list(fields.get(key)):
                rec.links.append((key, target))
        out.append(rec)
        by_id[nid] = rec
        raw[nid] = (meta, body)
    for e in g["edges"]:
        rel = EDGE_RELATION.get(e["kind"])
        if not rel or not e["source"].startswith("note:") or not e["target"].startswith("note:"):
            continue
        src = by_id.get(e["source"][5:])
        if src is not None:
            src.links.append((rel, e["target"][5:]))
    return out, raw


def read(path, opts, cfg) -> list[Record]:
    records, _ = read_notes(path, "markdown", cfg.lexicon if cfg is not None else None)
    return records
