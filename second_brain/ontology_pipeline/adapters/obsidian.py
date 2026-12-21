"""Adapter `obsidian`: an Obsidian vault. Read-only; it never touches `.obsidian/` or any note.

Everything that the `markdown` adapter reads, plus:

| Obsidian source | Record |
|---|---|
| front matter `tags:` and inline `#tag` in the body | `#facet/value` (for example `#genre/policy`) sets that facet when front matter has no value; a flat `#tag` is a `domain` value (option `flat_tags: domain`, or `ignore`) |
| front matter `aliases:` | aliases for link resolution |
| front-matter values written as `"[[Other note]]"` | the note name, as a link (`supersedes`, `derived_from`, `review`, `decided_by`) |
| inline fields `key:: value` (Dataview style) on their own line | `fields[key]` when front matter has no value; `[[x]]` values become links |
| `[[Note|alias]]`, `[[Note#Heading]]` | a `references` link to Note (graph.py already reads these forms) |
"""
from __future__ import annotations

import re

from ..._vault import as_list
from . import ALIASES, Record, infer_kind, strip_wikilink
from .markdown import FIELD_LINKS, read_notes

FACET_TAGS = ("domain", "genre", "lifecycle", "provenance", "sensitivity")
_TAG_RE = re.compile(r"(?<![\w#/&])#([A-Za-z][\w/-]*)")
_FIELD_RE = re.compile(r"^\s*([A-Za-z][\w -]{0,40}?)::\s*(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_WIKI_ALL = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


def _body_lines(body: str):
    fenced = False
    for line in body.splitlines():
        if _FENCE_RE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            yield line


def read(path, opts, cfg) -> list[Record]:
    records, raw = read_notes(path, "obsidian", cfg.lexicon if cfg is not None else None)
    flat = (opts or {}).get("flat_tags", "domain")
    for rec in records:
        rec.adapter = "obsidian"
        meta, body = raw[rec.id]
        rec.aliases += as_list(meta.get("aliases"))
        tags = [t.lstrip("#") for t in as_list(rec.fields.get("tags"))]
        inline = {}
        for line in _body_lines(body):
            if line.lstrip().startswith("#") and re.match(r"^\s*#{1,6}\s", line):
                continue                                  # a heading, not a tag
            m = _FIELD_RE.match(line)
            if m:
                key = m.group(1).strip().lower().replace(" ", "_")
                inline.setdefault(ALIASES.get(key, key), m.group(2))
            tags += _TAG_RE.findall(line)
        for key, val in inline.items():
            targets = _WIKI_ALL.findall(val)
            if key in FIELD_LINKS and targets:
                rec.links += [(key, t.strip()) for t in targets]
            if rec.fields.get(key) in (None, "", []):
                if not targets:
                    rec.fields[key] = strip_wikilink(val)
                else:
                    rec.fields[key] = targets[0].strip() if len(targets) == 1 else [x.strip() for x in targets]
        by_facet: dict[str, list] = {}
        for t in tags:
            head, sep, rest = t.partition("/")
            if sep and head.lower() in FACET_TAGS and rest:
                by_facet.setdefault(head.lower(), []).append(rest)
            elif not sep and flat == "domain":
                by_facet.setdefault("domain", []).append(t)
        for facet, vals in by_facet.items():
            if rec.fields.get(facet) in (None, "", []):
                uniq = list(dict.fromkeys(vals))
                rec.fields[facet] = uniq if facet == "domain" or len(uniq) > 1 else uniq[0]
        rec.kind = infer_kind(rec.fields)
    return records
