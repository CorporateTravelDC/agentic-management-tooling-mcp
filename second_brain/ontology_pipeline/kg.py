"""Pipeline stage 6: build the knowledge graph from the records and the review runs (read-only on every source).

    python -m second_brain.ontology_pipeline.kg --config org.yaml [--build-id ID] [--out DIR]

Writes `<out>/graph.ttl` (default out: `<storage.kg>`, default `kg/`) and `<out>/BUILD.json` (counts, issues by
rule, the blocking verdict and the input hashes). Like graph.py, it refuses an output folder inside a source.

Every edge has a predicate from stages 1 to 5 (the vocabulary, the mapping, the OWL core or the standards that the
core declares): typed edges only, no untyped weights. A link that resolves to no record is counted, not invented.
With `validation.blocking` set, a record that breaks a blocking rule stops the build (exit 1) before any write.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import adapters as ad
from . import reviews as rv
from . import turtle_lite as tl
from . import vocab as vc
from .config import (DCT, ORG, PROV, RDFS, TYPE, XSD, ADMS, OrgConfig, Vocabulary, load_config,
                     short_hash, slug, sha256_file)
from .validate import validate_records

_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_URL_RE = re.compile(r"^https?://[^\s<>\"{}|\\^`]+$")

LINK_PROPERTY = {"references": DCT + "references", "derived_from": PROV + "wasDerivedFrom",
                 "corrects": PROV + "wasRevisionOf", "summarises": PROV + "wasDerivedFrom"}
FACET_PROPERTY = {"genre": DCT + "type", "lifecycle": ADMS + "status", "sensitivity": DCT + "accessRights",
                  "domain": DCT + "subject", "entity": DCT + "relation"}
KIND_CLASS = {"document": "Document", "contribution": "Contribution", "decision": "Decision",
              "publication": "Publication"}
AGENT_CLASS = {"human": PROV + "Person", "person": PROV + "Person", "agent": PROV + "SoftwareAgent",
               "ai-agent": PROV + "SoftwareAgent", "imported": PROV + "SoftwareAgent",
               "import": PROV + "SoftwareAgent", "team": ORG + "OrganizationalUnit"}


def allowed_predicates(base: str) -> set[str]:
    """Every predicate that the builder may write. A test holds the graph to this list."""
    return {TYPE, RDFS + "label", DCT + "title", DCT + "creator", PROV + "wasAttributedTo", DCT + "created",
            DCT + "modified", DCT + "issued", DCT + "type", ADMS + "status", DCT + "accessRights", DCT + "subject",
            DCT + "relation", DCT + "source", DCT + "references", DCT + "identifier", DCT + "language",
            DCT + "description", DCT + "isPartOf", DCT + "date", PROV + "wasDerivedFrom", PROV + "wasRevisionOf",
            PROV + "wasAssociatedWith", PROV + "wasGeneratedBy", ORG + "memberOf", ORG + "unitOf",
            base + "authorKind", base + "supersedes", base + "partOfReview", base + "decidedBy",
            base + "checkOf", base + "checkStatus", base + "checkedAgainst"}


def _date(v: str):
    v = str(v).strip()
    if _DATETIME_RE.match(v):
        return tl.Literal(v, None, XSD + "dateTime")
    if _DATE_RE.match(v):
        return tl.Literal(v, None, XSD + "date")
    return None


def _vals(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [str(v).strip()] if str(v).strip() else []


class Builder:
    def __init__(self, cfg: OrgConfig, vocabulary: Vocabulary):
        self.cfg, self.voc, self.ns = cfg, vocabulary, cfg.base
        self.t: list = []
        self.unresolved = 0
        self.org = self.ns + "organisation"
        self.t += [(self.org, TYPE, ORG + "Organization"), (self.org, RDFS + "label", tl.Literal(cfg.name)),
                   (self.org, DCT + "identifier", tl.Literal(cfg.homepage))]
        self.agents: dict[str, str] = {}

    def node(self, rec: ad.Record) -> str:
        return f"{self.ns}doc-{slug(rec.id, 50)}-{short_hash(rec.adapter + ':' + rec.id, 8)}"

    def agent(self, name: str, cls: str | None = None) -> str:
        a = self.ns + "agent-" + slug(name)
        if a not in self.agents:
            self.agents[a] = name
            self.t += [(a, TYPE, PROV + "Agent"), (a, RDFS + "label", tl.Literal(name))]
        if cls:
            self.t.append((a, TYPE, cls))
            if cls == ORG + "OrganizationalUnit":
                self.t.append((a, ORG + "unitOf", self.org))
        return a

    def source(self, text: str) -> str:
        if _URL_RE.match(text):
            s = text
        else:
            s = self.ns + "source-" + short_hash(text, 12)
            self.t.append((s, RDFS + "label", tl.Literal(text)))
        self.t.append((s, TYPE, self.ns + "Source"))
        return s

    def records(self, records: list[ad.Record]) -> None:
        index: dict[str, str] = {}
        nodes = {}
        for rec in records:
            if rec.kind not in KIND_CLASS:
                continue
            n = self.node(rec)
            nodes[id(rec)] = n
            for key in [rec.id, rec.id.split("/")[-1], *rec.aliases, str(rec.fields.get("id") or "")]:
                if key:
                    index.setdefault(key.strip().lower(), n)
        reviews = {}
        superseded = []
        by_node = {nodes[id(r)]: r for r in records if id(r) in nodes}
        for rec in records:
            if rec.kind not in KIND_CLASS:
                continue
            n, f, lang = nodes[id(rec)], rec.fields, self.cfg.lang
            self.t += [(n, TYPE, self.ns + "Document")]
            if rec.kind != "document":
                self.t.append((n, TYPE, self.ns + KIND_CLASS[rec.kind]))
            self.t.append((n, DCT + "identifier", tl.Literal(rec.location)))
            for v in _vals(f.get("title"))[:1]:
                self.t.append((n, DCT + "title", tl.Literal(v, lang)))
            for key, prop in (("created", DCT + "created"), ("modified", DCT + "modified"),
                              ("published", DCT + "issued")):
                for v in _vals(f.get(key))[:1]:
                    d = _date(v)
                    if d is not None:
                        self.t.append((n, prop, d))
            for v in _vals(f.get("language"))[:1]:
                self.t.append((n, DCT + "language", tl.Literal(v)))
            kind_value = (_vals(f.get("provenance")) or _vals(f.get("author_kind")) or [None])[0]
            agent_cls = AGENT_CLASS.get(str(kind_value).lower()) if kind_value else None
            pk = self.voc.resolve("provenance", kind_value) if kind_value and self.voc.has_facet("provenance") else None
            if pk:
                self.t.append((n, self.ns + "authorKind", pk))
            teams = _vals(f.get("team"))
            for who in _vals(f.get("author")):
                a = self.agent(who, agent_cls)
                self.t += [(n, DCT + "creator", a), (n, PROV + "wasAttributedTo", a)]
                for team in teams:
                    self.t.append((a, ORG + "memberOf", self.agent(team, ORG + "OrganizationalUnit")))
            for facet, prop in FACET_PROPERTY.items():
                if not self.voc.has_facet(facet):
                    continue
                for v in _vals(f.get(facet)):
                    c = self.voc.resolve(facet, v)
                    if c:
                        self.t.append((n, prop, c))
            for v in _vals(f.get("source")):
                self.t.append((n, DCT + "source", self.source(v)))
            for who in _vals(f.get("decided_by")):
                if rec.kind == "decision":
                    self.t.append((n, self.ns + "decidedBy", self.agent(who)))
            for rel, target in rec.links:
                if rel in ("decided_by",):
                    continue
                if rel == "review":
                    r = self.ns + "review-" + slug(target)
                    reviews[r] = target
                    self.t.append((n, self.ns + "partOfReview", r))
                    continue
                dst = index.get(str(target).strip().lower()) or index.get(str(target).split("/")[-1].strip().lower())
                if dst is None or dst == n:
                    self.unresolved += dst is None
                    continue
                prop = self.ns + "supersedes" if rel == "supersedes" else LINK_PROPERTY.get(rel)
                if prop:
                    self.t.append((n, prop, dst))
                if rel == "supersedes":
                    superseded.append((rec.location, dst))
        for r, name in reviews.items():
            self.t += [(r, TYPE, self.ns + "Review"), (r, DCT + "identifier", tl.Literal(name))]
        self._index = index
        # supersedes also sets the state of the older document: report each one that does not say so
        want = self.voc.resolve("lifecycle", "superseded") if self.voc.has_facet("lifecycle") else None
        self.state_mismatch = sorted(
            {by_node[dst].location for _src, dst in superseded
             if want and self.voc.resolve("lifecycle", (_vals(by_node[dst].fields.get("lifecycle")) or [None])[0])
             != want})

    def reviews(self, reviews: list[rv.ReviewData]) -> None:
        index = getattr(self, "_index", {})
        for review in reviews:
            r = self.ns + "review-" + slug(review.id)
            f = review.fields
            self.t += [(r, TYPE, self.ns + "Review"), (r, DCT + "identifier", tl.Literal(review.id))]
            for v in _vals(f.get("title"))[:1]:
                self.t.append((r, DCT + "title", tl.Literal(v, self.cfg.lang)))
            for v in _vals(f.get("question"))[:1]:
                self.t.append((r, DCT + "description", tl.Literal(v, self.cfg.lang)))
            for who in _vals(f.get("convened_by")):
                self.t.append((r, PROV + "wasAssociatedWith", self.agent(who, AGENT_CLASS["human"])))
            for run, rows in review.runs.items():
                rn = f"{self.ns}run-{slug(review.id)}-{slug(run)}"
                self.t += [(rn, TYPE, PROV + "Activity"), (rn, self.ns + "partOfReview", r),
                           (rn, DCT + "identifier", tl.Literal(run))]
                for row in rows:
                    fid = row.get("finding")
                    if not fid:
                        continue
                    fn = f"{self.ns}finding-{slug(review.id)}-{slug(fid)}"
                    self.t += [(fn, TYPE, self.ns + "Finding"), (fn, DCT + "identifier", tl.Literal(fid))]
                    if row.get("statement"):
                        self.t.append((fn, DCT + "description", tl.Literal(row["statement"], self.cfg.lang)))
                    if row.get("stated_in"):
                        dst = index.get(row["stated_in"].strip().lower())
                        if dst:
                            self.t.append((fn, DCT + "isPartOf", dst))
                        else:
                            self.unresolved += 1
                    ck = f"{self.ns}check-{slug(review.id)}-{slug(run)}-{slug(fid)}"
                    self.t += [(ck, TYPE, self.ns + "Check"), (ck, self.ns + "checkOf", fn),
                               (ck, DCT + "isPartOf", rn)]
                    mark = self.voc.resolve("review-mark", row.get("mark"))
                    if mark:
                        self.t.append((ck, self.ns + "checkStatus", mark))
                    d = _date(row.get("checked_on", ""))
                    if d is not None:
                        self.t.append((ck, DCT + "date", d))
                    if row.get("checked_by"):
                        self.t.append((ck, PROV + "wasAssociatedWith", self.agent(row["checked_by"])))
                    if row.get("source"):
                        self.t.append((ck, self.ns + "checkedAgainst", self.source(row["source"])))


def build(cfg: OrgConfig, build_id: str = "manual", only=None) -> dict:
    vocabulary = Vocabulary(vc.compile_vocabulary(cfg), cfg.base)
    records = ad.load_records(cfg, only=only, with_reviews=False)
    reviews = ad.load_reviews(cfg, only=only)
    all_records = records + rv.review_records(reviews)
    report = validate_records(all_records, vocabulary, cfg.facets, cfg.blocking)
    b = Builder(cfg, vocabulary)
    b.records(records)
    b.reviews(reviews)
    activity = cfg.base + "build-" + slug(build_id)
    b.t += [(activity, TYPE, PROV + "Activity"), (activity, RDFS + "label", tl.Literal(f"graph build {build_id}"))]
    header = [f"# {cfg.name}: knowledge graph, build {build_id}, by second_brain.ontology_pipeline.kg. "
              "A view over the sources: rebuild it, never edit it."]
    text = tl.serialize(b.t, cfg.prefixes(), header)
    return {"text": text, "triples": len(set(b.t)), "records": len(records), "reviews": len(reviews),
            "checks": sum(len(rows) for r in reviews for rows in r.runs.values()),
            "duplicate_findings": sum(sum(r.duplicates.values()) for r in reviews),
            "unresolved_links": b.unresolved, "superseded_not_marked": getattr(b, "state_mismatch", []),
            "validation": {k: v for k, v in report.items() if k != "details"},
            "ok": report["ok"], "build_id": build_id}


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build the knowledge graph (Turtle) from the records and reviews.")
    ap.add_argument("--config", required=True)
    ap.add_argument("--build-id", default="manual", help="a label for this build, for example a UTC stamp")
    ap.add_argument("--out", help="output folder (default: storage.kg from org.yaml)")
    ap.add_argument("--adapter", action="append")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    out = Path(a.out) if a.out else cfg.storage_path("kg", "kg/")
    for name, opts in ad.enabled(cfg, a.adapter):
        src = cfg.resolve(opts.get("path"))
        if src is not None and src.is_dir() and _inside(out, src):
            print(f"kg: the output folder is inside the source of adapter {name}; choose another", file=sys.stderr)
            return 2
    res = build(cfg, a.build_id, a.adapter)
    if not res["ok"]:
        print("kg: BLOCKED by validation.blocking: " + json.dumps(res["validation"]["blocked_rules"]), file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    (out / "graph.ttl").write_text(res.pop("text"), encoding="utf-8")
    res["graph_sha256"] = sha256_file(out / "graph.ttl")
    (out / "BUILD.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"kg: {res['triples']} triples, {res['records']} records, {res['reviews']} reviews, "
          f"{res['checks']} checks -> {out / 'graph.ttl'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
