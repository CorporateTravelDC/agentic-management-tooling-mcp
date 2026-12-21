"""Adapter `csv_register`: one CSV register, for example a decision log or a policy register. Read-only.

Options in org.yaml (`adapters: csv_register:`):

| Option | Default | Meaning |
|---|---|---|
| `path` | (required) | the CSV file (UTF-8, first row = header) |
| `id_column` | `id` | the column with a stable row id; without it the id is `row-<n>` |
| `kind` | (from the row) | document, contribution, decision or publication for every row |
| `list_separator` | `;` | separator for columns that hold more than one value |
| `columns` | (none) | a mapping from header name to front-matter key, for headers that differ |

| CSV | Record |
|---|---|
| `id_column` value | `id` |
| each header (after `columns`, then the key aliases) | a field; a cell with `list_separator` becomes a list |
| empty cell | no value |
| `supersedes`, `derived_from`, `review`, `decided_by` cells | links of the same name |
| `<file name>:row <n>` | `location` |
"""
from __future__ import annotations

import csv
from pathlib import Path

from . import Record, canonical, infer_kind

LIST_KEYS = {"domain", "entity", "author", "decided_by", "supersedes", "derived_from", "tags"}
LINK_KEYS = ("supersedes", "derived_from", "review", "decided_by")


def read(path, opts, cfg) -> list[Record]:
    path = Path(path)
    opts = opts or {}
    id_col = opts.get("id_column", "id")
    sep = opts.get("list_separator", ";")
    columns = {str(k).strip().lower(): str(v) for k, v in (opts.get("columns") or {}).items()}
    out = []
    with open(path, encoding="utf-8", newline="") as f:
        for n, row in enumerate(csv.DictReader(f), 2):
            raw = {}
            for k, v in row.items():
                if k is None:
                    continue
                key = columns.get(k.strip().lower(), k.strip())
                v = (v or "").strip()
                if not v:
                    continue
                parts = [x.strip() for x in v.split(sep) if x.strip()] if sep in v else [v]
                raw[key] = parts if (len(parts) > 1 or key.lower() in LIST_KEYS) else parts[0]
            fields = canonical(raw)
            rid = str(row.get(id_col) or "").strip() or f"row-{n}"
            fields.setdefault("id", rid)
            kind = opts.get("kind") or infer_kind(fields)
            rec = Record(id=rid, kind=kind, fields=fields, adapter="csv_register", location=f"{path.name}:row {n}",
                         aliases=[str(fields["title"])] if fields.get("title") else [])
            for key in LINK_KEYS:
                vals = fields.get(key)
                for t in (vals if isinstance(vals, list) else [vals] if vals else []):
                    rec.links.append((key, t))
            out.append(rec)
    return out
