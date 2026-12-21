"""Review records: one folder for each review, one CSV file for each run (read-only).

    reviews/<review-id>/review.md          front matter: title, convened_by, question, mode, deadline
    reviews/<review-id>/runs/<run-id>.csv  one row for each re-checked finding

Run file columns:

| Column | Required | Meaning |
|---|---|---|
| finding | yes | A stable finding id inside this review, for example `F-03`. The same id in every run. |
| statement | no | The claim, in one sentence. |
| stated_in | no | The document that states it (an id, a path or a title). |
| source | no | What the check read: a URL, or a short text when there is no URL. |
| mark | yes | still-true, changed or could-not-recheck (any label of the review-mark scheme). |
| checked_on | yes | YYYY-MM-DD. |
| checked_by | yes | A member identifier. |

A review is a group activity on one question. A council (participants read each other) and an arena (they work
blind until a person closes the round) are two kinds of review: put `mode: council` or `mode: arena` in review.md.
A copy of a finding counts once: when one run file names the same finding twice, the first row counts and the
copy is reported.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from .._vault import parse_front_matter
from .adapters import Record, canonical

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


@dataclass
class ReviewData:
    id: str
    fields: dict
    runs: dict = field(default_factory=dict)        # run id -> list of row dicts, in file order
    duplicates: dict = field(default_factory=dict)  # run id -> count of copied finding rows
    location: str = ""
    adapter: str = "reviews"


def read_folder(root) -> list[ReviewData]:
    root = Path(root)
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        if not _ID_RE.fullmatch(d.name):
            continue
        meta = {}
        if (d / "review.md").is_file():
            meta, _ = parse_front_matter((d / "review.md").read_text(encoding="utf-8"))
        rv = ReviewData(id=d.name, fields=canonical(meta), location=f"{d.name}/review.md")
        runs = d / "runs"
        if runs.is_dir():
            for f in sorted(runs.glob("*.csv")):
                rows, seen, dup = [], set(), 0
                with open(f, encoding="utf-8", newline="") as fh:
                    for row in csv.DictReader(fh):
                        row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                        fid = row.get("finding", "")
                        if fid and fid in seen:
                            dup += 1
                            continue
                        seen.add(fid)
                        rows.append(row)
                rv.runs[f.stem] = rows
                rv.duplicates[f.stem] = dup
        out.append(rv)
    return out


def review_records(reviews: list[ReviewData]) -> list[Record]:
    """Each review and each check row as a Record, so that validate.py and backtest.py see them."""
    out = []
    for rv in reviews:
        out.append(Record(id=f"review:{rv.id}", kind="review", fields=rv.fields, adapter=rv.adapter,
                          location=rv.location or rv.id))
        for run, rows in rv.runs.items():
            for n, row in enumerate(rows, 2):
                out.append(Record(id=f"check:{rv.id}:{run}:{row.get('finding', n)}", kind="check",
                                  fields=dict(row), adapter=rv.adapter,
                                  location=f"{rv.id}/runs/{run}.csv:row {n}"))
    return out
