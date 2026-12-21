"""Adapter `rdf_export`: another system's Turtle export of reviews, findings, checks and contributions. Read-only.

Use it when an organisation already keeps review records as RDF (for example a larger platform with its own
second brain). A mapping file says which source classes and properties mean what. Example:
`example/rdf-export/mapping.json`.

    {
      "namespace": "https://records.example.net/ns/",     the source namespace (local names are joined to it)
      "files": ["reviews.ttl"],                            optional; default every *.ttl in the folder
      "classes":    {"review": "Panel", "contribution": "Submission", "finding": "Claim", "check": "Recheck"},
      "properties": {"part_of_review": "inPanel", "check_of": "recheckOf", "mark": "outcome",
                     "stated_in": "statedIn", "source": "checkedAgainst", "finding_key": "claimKey",
                     "run": "runLabel", "checked_on": "http://purl.org/dc/terms/date",
                     "checked_by": "http://www.w3.org/ns/prov#wasAssociatedWith",
                     "title": "http://www.w3.org/2000/01/rdf-schema#label",
                     "author": "http://www.w3.org/ns/prov#wasAttributedTo",
                     "created": "http://purl.org/dc/terms/created"},
      "marks":      {"outcome-ok": "still-true", "outcome-moved": "changed", "outcome-partly": "changed",
                     "outcome-unreachable": "could-not-recheck"},
      "defaults":   {"convened_by": "import", "checked_by": "import"},
      "contributions": {"path": "contributions",
                        "pattern": "(?P<review>[^/]+)/(?P<author>[^/]+)/(?P<stamp>\\\\d{8}T\\\\d{6}Z)-[^/]*\\\\.md$"}
    }

| Source | Result |
|---|---|
| an individual of `classes.review` | a review (title from `properties.title`) |
| an individual of `classes.contribution` | a Record of kind contribution; `part_of_review` -> field `review` |
| an individual of `classes.check` | one row in a review run: `check_of` -> finding, `mark` (via `marks`), `checked_on`, `checked_by`, `source` |
| the finding of a check | `finding_key` (else its local name) is the finding id; `stated_in` and its title -> `stated_in`, `statement` |
| `run` value of a check | the run id (else the check date) |
| a file under `contributions.path` that matches `pattern` | a Record of kind contribution, with its front matter; group `review` sets the review when it starts with `review_prefix` (default: any) |
| `properties.review_title` (else `title`) of a review | the review title |
| a source mark that is not in `marks` | the local name as it is (the validator then reports `unknown-concept`) |
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..._vault import parse_front_matter
from .. import turtle_lite as tl
from ..config import TYPE
from . import Record, canonical
from ..reviews import ReviewData


def _iri(ns: str, name: str) -> str:
    return name if "://" in name else ns + name


def _local(term, ns: str) -> str:
    if isinstance(term, tl.Literal):
        return term.value
    if term.startswith(ns):
        return term[len(ns):]
    return re.split(r"[/#]", term)[-1]


def _load(path: Path, m: dict):
    names = m.get("files") or sorted(p.name for p in path.glob("*.ttl"))
    triples = []
    for n in names:
        triples += tl.parse((path / n).read_text(encoding="utf-8"))[0]
    return triples


def _mapping(opts, cfg) -> dict:
    mp = cfg.resolve(opts.get("mapping")) if cfg is not None else Path(opts["mapping"])
    return json.loads(Path(mp).read_text(encoding="utf-8"))


def _index(triples):
    by: dict = {}
    for s, p, o in triples:
        by.setdefault(s, {}).setdefault(p, []).append(o)
    return by


def _first(by, s, p):
    v = by.get(s, {}).get(p)
    return v[0] if v else None


def read(path, opts, cfg) -> list[Record]:
    path = Path(path)
    m = _mapping(opts, cfg)
    ns, cls, prop = m["namespace"], m.get("classes", {}), m.get("properties", {})
    triples = _load(path, m)
    by = _index(triples)
    P = {k: _iri(ns, v) for k, v in prop.items()}
    out = []
    if "contribution" in cls:
        want = _iri(ns, cls["contribution"])
        for s in sorted({s for s, p, o in triples if p == TYPE and o == want}):
            raw = {}
            for key in ("title", "author", "created"):
                v = _first(by, s, P.get(key, ""))
                if v is not None:
                    raw[key] = _local(v, ns)
            rv = _first(by, s, P.get("part_of_review", ""))
            if rv is not None:
                raw["review"] = _local(rv, ns)
            raw.setdefault("provenance", "imported")
            fields = canonical(raw)
            fields["kind"] = "contribution"
            rec = Record(id=_local(s, ns), kind="contribution", fields=fields, adapter="rdf_export",
                         location=f"rdf:{_local(s, ns)}")
            if fields.get("review"):
                rec.links.append(("review", fields["review"]))
            out.append(rec)
    c = m.get("contributions")
    if c:
        root = path / c.get("path", "contributions")
        pat = re.compile(c["pattern"])
        for f in sorted(root.rglob("*.md")) if root.is_dir() else []:
            rel = f.relative_to(root).as_posix()
            mt = pat.search(rel)
            if not mt:
                continue
            meta, _ = parse_front_matter(f.read_text(encoding="utf-8", errors="replace"))
            fields = canonical(meta)
            g = mt.groupdict()
            fields.setdefault("author", g.get("author"))
            group = g.get("review") or ""
            if group and group.startswith(c.get("review_prefix", "")):
                fields.setdefault("review", group)
            fields.setdefault("provenance", "imported")
            fields["kind"] = "contribution"
            rec = Record(id=rel[:-3], kind="contribution", fields=fields, adapter="rdf_export", location=rel)
            if fields.get("review"):
                rec.links.append(("review", fields["review"]))
            out.append(rec)
    return out


def read_reviews(path, opts, cfg) -> list[ReviewData]:
    path = Path(path)
    m = _mapping(opts, cfg)
    ns, cls, prop = m["namespace"], m.get("classes", {}), m.get("properties", {})
    marks, defaults = m.get("marks", {}), m.get("defaults", {})
    triples = _load(path, m)
    by = _index(triples)
    P = {k: _iri(ns, v) for k, v in prop.items()}

    def val(s, key):
        v = _first(by, s, P.get(key, ""))
        return None if v is None else _local(v, ns)

    reviews: dict[str, ReviewData] = {}
    if "review" in cls:
        want = _iri(ns, cls["review"])
        for s in sorted({s for s, p, o in triples if p == TYPE and o == want}):
            rid = _local(s, ns)
            title = val(s, "review_title") or val(s, "title") or rid
            fields = {"title": title, "convened_by": val(s, "convened_by") or defaults.get("convened_by")}
            reviews[rid] = ReviewData(id=rid, fields={k: v for k, v in fields.items() if v},
                                      location=f"rdf:{rid}", adapter="rdf_export")
    contrib_review = {}
    for s, p, o in triples:
        if p == P.get("part_of_review"):
            contrib_review[s] = _local(o, ns)
    if "check" in cls:
        want = _iri(ns, cls["check"])
        for s in sorted({s for s, p, o in triples if p == TYPE and o == want}):
            finding = _first(by, s, P.get("check_of", ""))
            if finding is None:
                continue
            fid = val(finding, "finding_key") or _local(finding, ns)
            stated = _first(by, finding, P.get("stated_in", ""))
            rid = contrib_review.get(stated) or val(s, "part_of_review") or "unassigned"
            mark_raw = val(s, "mark") or ""
            row = {"finding": fid, "mark": marks.get(mark_raw, mark_raw),
                   "checked_on": val(s, "checked_on") or "", "checked_by": val(s, "checked_by") or defaults.get("checked_by", ""),
                   "source": val(s, "source") or val(finding, "source") or "",
                   "stated_in": _local(stated, ns) if stated else "", "statement": val(finding, "title") or ""}
            run = val(s, "run") or row["checked_on"] or "run"
            rv = reviews.setdefault(rid, ReviewData(id=rid, fields={"title": rid}, location=f"rdf:{rid}",
                                                    adapter="rdf_export"))
            rows = rv.runs.setdefault(run, [])
            if any(r["finding"] == fid for r in rows):
                rv.duplicates[run] = rv.duplicates.get(run, 0) + 1
                continue
            rows.append(row)
    return [reviews[k] for k in sorted(reviews)]
