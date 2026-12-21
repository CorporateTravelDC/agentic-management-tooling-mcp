"""Adapter `export_json`: a folder of JSON exports from any tool, mapped by a small mapping file. Read-only.

Options: `path` (the folder, read recursively for `*.json`) and `mapping` (the mapping file, JSON). Example
(`example/exports/mapping.json`):

    {
      "records": "items",                  dotted path to the list of records in each file; "" = the file itself
      "id": "uid",                         dotted path to a stable id
      "kind": "document",                  optional: one kind for every record
      "fields": {                          front-matter key -> dotted path; "a.b[]" collects a list,
        "title": "name",                   "a[].b" takes b from each item of list a
        "author": "owner.handle",
        "created": "meta.created_at",
        "domain": "labels[]"
      },
      "links": {"derived_from": "parent_uid"},
      "defaults": {"provenance": "imported", "lifecycle": "approved"},
      "values": {"genre": {"Meeting notes": "meeting"}}     optional: source value -> vocabulary value
    }

| Source | Record |
|---|---|
| `id` path | `id` |
| each `fields` path | the field (a list path gives a list) |
| `defaults` | a field when the source has no value |
| `values` | a field value after translation (source wording to the organisation's vocabulary) |
| `links` paths | links of the same name |
| `<file>#<n>` | `location` |
"""
from __future__ import annotations

import json
from pathlib import Path

from . import Record, canonical, infer_kind


class MappingError(ValueError):
    pass


def resolve(obj, path: str):
    """Value at a dotted path. 'a.b' -> obj[a][b]; 'a[]' -> the list at a; 'a[].b' -> [x[b] for x in a]."""
    if not path:
        return obj
    head, _, rest = path.partition(".")
    if head.endswith("[]"):
        items = obj.get(head[:-2]) if isinstance(obj, dict) else None
        if not isinstance(items, list):
            return None
        vals = [resolve(x, rest) for x in items] if rest else items
        return [v for v in vals if v not in (None, "", [])]
    if not isinstance(obj, dict):
        return None
    return resolve(obj.get(head), rest) if rest else obj.get(head)


def load_mapping(path) -> dict:
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(m.get("fields"), dict) or "id" not in m:
        raise MappingError("a mapping needs `id` and a `fields` object")
    return m


def _text(v):
    if isinstance(v, list):
        return [str(x) for x in v]
    return None if v is None else str(v)


def read(path, opts, cfg) -> list[Record]:
    folder = Path(path)
    mpath = (cfg.resolve(opts.get("mapping")) if cfg is not None else Path(opts["mapping"]))
    m = load_mapping(mpath)
    out = []
    files = sorted(p for p in folder.rglob("*.json") if p.resolve() != Path(mpath).resolve())
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        items = resolve(data, m.get("records", ""))
        items = items if isinstance(items, list) else [items]
        for n, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            raw = {k: _text(resolve(item, p)) for k, p in m["fields"].items()}
            for k, v in (m.get("defaults") or {}).items():
                if raw.get(k) in (None, "", []):
                    raw[k] = v
            for k, table in (m.get("values") or {}).items():
                if isinstance(raw.get(k), list):
                    raw[k] = [table.get(x, x) for x in raw[k]]
                elif raw.get(k) is not None:
                    raw[k] = table.get(raw[k], raw[k])
            fields = canonical({k: v for k, v in raw.items() if v not in (None, "", [])})
            rid = str(resolve(item, m["id"]) or f"{f.stem}-{n}")
            fields.setdefault("id", rid)
            rec = Record(id=rid, kind=m.get("kind") or infer_kind(fields), fields=fields, adapter="export_json",
                         location=f"{f.relative_to(folder).as_posix()}#{n}",
                         aliases=[str(fields["title"])] if fields.get("title") else [])
            for rel, p in (m.get("links") or {}).items():
                v = resolve(item, p)
                for t in (v if isinstance(v, list) else [v] if v else []):
                    rec.links.append((rel, str(t)))
            out.append(rec)
    return out
