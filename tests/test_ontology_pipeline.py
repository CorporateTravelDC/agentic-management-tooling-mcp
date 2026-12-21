"""tests/test_ontology_pipeline.py -- second_brain/ontology_pipeline on the synthetic Example Organisation.

Every value is synthetic (example.org, example.net, member-a01 and the like). Each test copies the example folder
into a temporary folder, so no test writes to the package.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from second_brain.ontology_pipeline import (adapters, backtest, changes, config, init, kg, reviews,  # noqa: E402
                                            shadow, turtle_lite as tl, validate, vocab)

PKG = ROOT / "second_brain" / "ontology_pipeline"
EXAMPLE = PKG / "example"
SKOS, DCT, SH, RDFS = config.SKOS, config.DCT, config.SH, config.RDFS


def _hashes(d: Path) -> dict:
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(d.rglob("*")) if p.is_file()}


@pytest.fixture
def org(tmp_path):
    """A copy of the example, with the package's ontology and lexicon as absolute paths."""
    d = tmp_path / "org"
    shutil.copytree(EXAMPLE, d)
    y = (d / "org.yaml").read_text()
    y = y.replace("../../ontology.example.json", str(ROOT / "second_brain" / "ontology.example.json"))
    y = y.replace("../../lexicon.example.json", str(ROOT / "second_brain" / "lexicon.example.json"))
    (d / "org.yaml").write_text(y)
    return d


def cfg_of(d: Path, **edits):
    y = (d / "org.yaml").read_text()
    for old, new in edits.items():
        y = y.replace(old.replace("__", " "), new)
    (d / "org.yaml").write_text(y)
    return config.load_config(d / "org.yaml")


def voc_of(cfg):
    return config.Vocabulary(vocab.compile_vocabulary(cfg), cfg.base)


# ---- 1. init and configuration ----------------------------------------------------------------------------

def test_init_writes_a_namespace_substituted_set(org):
    y = (org / "org.yaml").read_text()
    y = y.replace("https://example.org/ns/kb/", "https://example.com/ns/other/").replace("prefix: ex", "prefix: oth")
    y = y.replace("name: Example Organisation", "name: Sample Practice")
    (org / "org.yaml").write_text(y)
    cfg = config.load_config(org / "org.yaml")
    rep = init.init(cfg)
    out = org / "build" / "0.1.0"
    assert set(rep["status"]) == {"vocab.ttl", "mapping.ttl", "shapes.ttl", "core.ttl", "INIT.json"}
    for name in ("vocab.ttl", "mapping.ttl", "shapes.ttl", "core.ttl"):
        text = (out / name).read_text()
        assert not re.search(r"\{\{[A-Za-z_:-]+\}\}", text) and "example.org/ns/kb" not in text
        triples, prefixes = tl.parse(text)
        assert prefixes["oth"] == "https://example.com/ns/other/"
        assert any(isinstance(s, str) and s.startswith("https://example.com/ns/other/") for s, _p, _o in triples)
    core, _ = tl.parse((out / "core.ttl").read_text())
    desc = [o.value for s, p, o in core if s == "https://example.com/ns/other/core" and p == DCT + "description"]
    assert desc and desc[0].startswith("Ontological commitment. Sample Practice agrees")
    assert init.init(cfg)["status"]["vocab.ttl"] == "unchanged"          # same input, same bytes
    with open(org / "glossary.csv", "a") as f:
        f.write('payroll,payroll,,"The work to pay members.",,finance,,,,\n')
    with pytest.raises(init.InitError):                                  # create-only: a change needs a new version
        init.init(config.load_config(org / "org.yaml"))
    cfg2 = cfg_of(org, **{"version: 0.1.0": "version: 0.2.0"})
    assert init.init(cfg2)["status"]["vocab.ttl"] == "written"
    assert (org / "build" / "0.2.0" / "vocab.ttl").is_file()


def test_init_cli_and_config_errors(org, capsys):
    assert init.main(["--config", str(org / "org.yaml")]) == 0
    y = (org / "org.yaml").read_text()
    bad = y.replace("base: https://example.org/ns/kb/", "base: https://example.org/ns/kb").replace(
        "prefix: ex", "prefix: dct").replace("review-mark, entity]", "entity]")
    (org / "bad.yaml").write_text(bad)
    with pytest.raises(config.ConfigError) as e:
        config.load_config(org / "bad.yaml")
    msg = str(e.value)
    assert "namespace.base" in msg and "namespace.prefix" in msg and "review-mark" in msg


# ---- 2. templates are generic ------------------------------------------------------------------------------

# A deployment can list its own names (one word per line) in a local file and point
# ONTOLOGY_PIPELINE_DENYLIST at it: no template, example or module may contain one of those words. The list stays
# local, so this public test never prints a private name. The generic checks below always run.
_EMAIL_RE = re.compile(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})")
_IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_SAFE_MAIL = re.compile(r"(^|\.)example\.(org|com|net)$|\.invalid$")


def _denylist() -> set[str]:
    path = os.environ.get("ONTOLOGY_PIPELINE_DENYLIST")
    if not path:
        return set()
    return {w.strip().lower() for w in Path(path).read_text(encoding="utf-8").splitlines()
            if w.strip() and not w.startswith("#")}


def test_templates_and_examples_name_no_deployment():
    deny = _denylist()
    files = [p for p in PKG.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    files += [ROOT / "second_brain" / "ontology.example.json", Path(__file__)]
    hits = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace").lower()
        if deny and any(w in text for w in deny):
            hits.append(f"{p.name}: a denylisted word")
        for m in _EMAIL_RE.finditer(text):
            if not _SAFE_MAIL.search(m.group(1)):
                hits.append(f"{p.name}: an address outside example.* / .invalid")
        for m in _IPV4_RE.finditer(text):
            a, b = int(m.group(1)), int(m.group(2))
            if not ((a, b) in ((192, 0), (198, 51), (203, 0)) or a == 127):
                hits.append(f"{p.name}: an IPv4 address outside the documentation ranges")
        if re.search(r"\b[a-z]+-agent-(?:anthropic|openai|xai)", text):
            hits.append(f"{p.name}: an agent account name")
    assert not hits, sorted(set(hits))


# ---- 3. vocabulary (stages 1, 3, 4) ------------------------------------------------------------------------

def test_vocabulary_loads_and_resolves_labels(org):
    cfg = config.load_config(org / "org.yaml")
    t = vocab.compile_vocabulary(cfg)
    v = config.Vocabulary(t, cfg.base)
    concepts = {s for s, p, o in t if p == config.TYPE and o == SKOS + "Concept"}
    for c in concepts:
        preds = {p for s, p, o in t if s == c}
        assert {SKOS + "prefLabel", SKOS + "definition", SKOS + "notation", SKOS + "inScheme"} <= preds, c
    ns = cfg.base
    assert v.resolve("genre", "minutes") == ns + "genre-meeting"
    assert v.resolve("genre", "Decision record") == ns + "genre-decision-record"
    assert v.resolve("genre", "ADR") == ns + "genre-decision-record"
    assert v.resolve("review-mark", "partly changed") == ns + "review-mark-changed"
    assert v.resolve("review-mark", "could not re-check") == ns + "review-mark-could-not-recheck"
    assert v.resolve("lifecycle", "inbox") == ns + "lifecycle-inbox"          # 1.0 values still resolve
    assert v.resolve("domain", "vendor") == ns + "domain-supplier"
    assert v.resolve("domain", "writing") is None                             # domain_source: glossary
    assert v.resolve("entity", "Project Alpha") == ns + "entity-example-project-alpha"
    assert (ns + "domain-supplier", SKOS + "broader", ns + "domain-procurement") in t
    assert (ns + "domain-procurement", SKOS + "narrower", ns + "domain-supplier") in t
    assert (ns + "domain-procurement", SKOS + "closeMatch", "https://vocab.example.net/terms/procurement") in t


@pytest.mark.parametrize("row,needle", [
    ('operations,dup,,"A dup.",,,,,,', "used twice"),
    ('nodef,no definition,,,,,,,,', "no definition"),
    ('clash,clash,finance,"An alt label clash.",,,,,,', "is the pref_label of finance"),
    ('badlink,bad link,,"A bad IRI.",,,,not-an-iri,,', "not a full http(s) IRI"),
    ('orphan,orphan,,"Unknown broader.",,nowhere,,,,', "not a glossary id"),
])
def test_glossary_errors(org, row, needle):
    with open(org / "glossary.csv", "a") as f:
        f.write(row + "\n")
    with pytest.raises(vocab.GlossaryError, match=re.escape(needle)):
        vocab.compile_vocabulary(config.load_config(org / "org.yaml"))


def test_glossary_yaml_form(org):
    (org / "glossary.yaml").write_text("terms:\n  archive-room:\n    pref_label: archive room\n"
                                       "    definition: The room for paper records.\n    alt_labels: [records room]\n")
    cfg = cfg_of(org, **{"glossary: glossary.csv": "glossary: glossary.yaml"})
    assert voc_of(cfg).resolve("domain", "records room") == cfg.base + "domain-archive-room"


def test_ontology_json_keeps_every_1_0_value():
    spec = json.loads((ROOT / "second_brain" / "ontology.example.json").read_text())
    f = spec["facets"]
    assert {"domain", "genre", "lifecycle", "provenance", "entity", "derivation", "linkage"} <= set(f)
    assert {"writing", "health", "finance", "projects", "learning", "home"} <= set(f["domain"]["values"])
    assert {"daily", "note", "synthesis", "meeting", "raw-capture"} <= set(f["genre"]["values"])
    assert {"inbox", "triaged", "filed", "synthesised", "archived"} <= set(f["lifecycle"]["values"])
    assert {"human", "agent", "imported", "reviewed", "unreviewed"} <= set(f["provenance"]["values"])
    assert all(isinstance(v, str) for facet in f.values() for v in (facet.get("values") or {}).values())


# ---- 4. ontology core (stage 5) ----------------------------------------------------------------------------

def test_core_custom_elements_are_justified(org):
    cfg = config.load_config(org / "org.yaml")
    text = init.render_template("core.ttl.tmpl", cfg)
    t, _ = tl.parse(text)
    ns = cfg.base
    kinds = {config.OWL + k for k in ("Class", "ObjectProperty", "DatatypeProperty", "AnnotationProperty")}
    custom = {s for s, p, o in t if p == config.TYPE and o in kinds and s.startswith(ns)}
    assert {ns + c for c in ("Document", "Contribution", "Review", "Finding", "Source", "Check", "Decision",
                             "Publication")} <= custom
    assert {ns + p for p in ("checkedAgainst", "checkStatus", "supersedes", "decidedBy", "partOfReview")} <= custom
    for s in custom:
        preds = {p for s2, p, o in t if s2 == s}
        assert {RDFS + "label", RDFS + "comment", ns + "justification"} <= preds, s
    assert not [1 for s, p, o in t if p in (config.OWL + "equivalentClass", config.OWL + "equivalentProperty")]
    assert (ns + "Review", SKOS + "altLabel", tl.Literal("council", "en")) in t
    assert (ns + "Check", RDFS + "subClassOf", config.PROV + "Activity") in t


# ---- 5. shapes and validator agree (stage 2) ---------------------------------------------------------------

def _shape_rules(text: str, cfg) -> dict:
    t, _ = tl.parse(text)
    by: dict = {}
    for s, p, o in t:
        by.setdefault(s, {}).setdefault(p, []).append(o)
    pre = cfg.prefixes()
    out = {}
    for shape, props in by.items():
        if config.TYPE not in props or SH + "NodeShape" not in props[config.TYPE]:
            continue
        target = props[SH + "targetClass"][0][len(cfg.base):]
        for ps in props.get(SH + "property", []):
            d = by[ps]
            name = d[SH + "name"][0].value
            kind = "any"
            if SH + "in" in d:
                kind = ("concept", sorted(tl.collection(t, d[SH + "in"][0])))
            elif SH + "hasValue" in d:
                kind = ("has", d[SH + "hasValue"][0])
            elif SH + "or" in d:
                kind = "date"
            elif SH + "nodeKind" in d:
                kind = {SH + "IRI": "ref", SH + "Literal": "literal"}[d[SH + "nodeKind"][0]]
            out[name] = {"shape": target, "path": tl.term_text(d[SH + "path"][0], pre),
                         "min": int(d[SH + "minCount"][0].value) if SH + "minCount" in d else 0,
                         "max": int(d[SH + "maxCount"][0].value) if SH + "maxCount" in d else None,
                         "kind": kind, "severity": "Warning" if SH + "severity" in d else "Violation"}
    return out


def _rule_view(r, cfg, voc):
    if r.has_value:
        kind = ("has", voc.resolve(r.facet, r.has_value))
    elif r.kind == "concept":
        kind = ("concept", voc.concept_list(r.facet))
    else:
        kind = r.kind
    return {"shape": r.shape, "path": r.path.replace("@:", cfg.prefix + ":"), "min": r.min, "max": r.max,
            "kind": kind, "severity": r.severity}


@pytest.mark.parametrize("facets", [None, "[domain, genre, lifecycle, review-mark]"])
def test_shapes_and_validator_agree(org, facets):
    if facets:
        cfg_of(org, **{"facets: [domain, genre, lifecycle, provenance, sensitivity, review-mark, entity]":
                       f"facets: {facets}"})
    cfg = config.load_config(org / "org.yaml")
    voc_t = vocab.compile_vocabulary(cfg)
    voc = config.Vocabulary(voc_t, cfg.base)
    shapes = _shape_rules(init.render_template("shapes.ttl.tmpl", cfg, voc_t), cfg)
    rules = {r.id: _rule_view(r, cfg, voc) for r in validate.active_rules(cfg.facets)}
    assert set(shapes) == set(rules)
    for rid in rules:
        assert shapes[rid] == rules[rid], rid
    if facets:
        assert "doc-sensitivity" not in shapes and "publication-public" not in shapes


def test_validator_reports_value_classes_never_values(org):
    cfg = config.load_config(org / "org.yaml")
    voc = voc_of(cfg)
    fields = {"title": ["a", "b"], "author": "member-a01", "created": "21 Dec", "genre": "poem",
              "lifecycle": "draft", "domain": "secret-project-name"}
    issues = validate.validate_fields(fields, "document", voc)
    got = {i["rule"]: i["value_class"] for i in issues}
    assert got == {"doc-title": "too-many", "doc-created": "not-a-date", "doc-genre": "unknown-concept",
                   "doc-domain": "unknown-concept"}
    assert "secret-project-name" not in json.dumps(issues) and "poem" not in json.dumps(issues)
    pub = validate.validate_fields({"title": "t", "author": "a", "created": "2026-12-01", "genre": "report",
                                    "lifecycle": "approved", "published": "2026-12-02",
                                    "sensitivity": "internal"}, "publication", voc)
    assert [i["rule"] for i in pub] == ["publication-public"] and pub[0]["value_class"] == "wrong-value"


def test_blocking_none_all_and_list(org, capsys):
    assert validate.main(["--config", str(org / "org.yaml")]) == 0           # none: report only
    cfg_of(org, **{"blocking: none": "blocking: all"})
    assert validate.main(["--config", str(org / "org.yaml")]) == 1           # legacy notes break doc-title
    cfg_of(org, **{"blocking: all": "blocking: [doc-lifecycle, check-mark]"})
    assert validate.main(["--config", str(org / "org.yaml")]) == 0           # CLEAN rules only
    cfg_of(org, **{"blocking: [doc-lifecycle, check-mark]": "blocking: [doc-title]"})
    assert validate.main(["--config", str(org / "org.yaml")]) == 1
    assert validate.is_blocking("doc-domain", "Warning", "all") is False


# ---- 6. adapters (each read-only, each on its synthetic fixture) ---------------------------------------------

def _by_id(records):
    return {r.id: r for r in records}


def test_markdown_adapter(org):
    before = _hashes(org / "notes")
    cfg = config.load_config(org / "org.yaml")
    recs = _by_id(adapters.get_adapter("markdown").read(org / "notes", {}, cfg))
    assert _hashes(org / "notes") == before
    v2 = recs["policies/2026-11-15-travel-policy-v2"]
    assert v2.kind == "document" and ("supersedes", "Travel policy") in v2.links
    meet = recs["meetings/2026-12-02-operations-meeting"]
    assert ("references", "policies/2026-11-15-travel-policy-v2") in meet.links
    assert ("derived_from", "policies/2026-11-15-travel-policy-v2") in meet.links
    assert recs["drafts/2026-12-10-supplier-brief"].kind == "contribution"
    assert recs["legacy/2025-03-04-first-notes"].fields.get("title") is None


def test_obsidian_adapter(org):
    vault = org / "obsidian-vault"
    before = _hashes(vault)
    cfg = config.load_config(org / "org.yaml")
    recs = _by_id(adapters.get_adapter("obsidian").read(vault, {"flat_tags": "domain"}, cfg))
    assert _hashes(vault) == before and set(recs) == {"Supplier review notes", "Decisions/Use the approved list"}
    n = recs["Supplier review notes"]
    assert n.fields["genre"] == "meeting" and n.fields["lifecycle"] == "draft"
    assert n.fields["domain"] == ["procurement", "supplier"] and n.fields["sensitivity"] == "internal"
    assert "supplier notes" in n.aliases
    assert ("derived_from", "Decisions/Use the approved list") in n.links
    assert ("references", "Decisions/Use the approved list") in n.links
    d = recs["Decisions/Use the approved list"]
    assert d.kind == "decision" and d.fields["decided_by"] == "Board of members"
    voc = voc_of(cfg)
    assert validate.validate_fields(n.fields, n.kind, voc) == []


def test_csv_register_adapter(org):
    cfg = config.load_config(org / "org.yaml")
    recs = _by_id(adapters.get_adapter("csv_register").read(org / "registers" / "decisions.csv", {}, cfg))
    d1 = recs["D-001"]
    assert d1.kind == "decision" and d1.fields["decided_by"] == ["member-a01", "member-c03"]
    assert d1.fields["domain"] == ["procurement", "travel"] and d1.location == "decisions.csv:row 2"
    (org / "registers" / "other.csv").write_text("Ref,Name,Owner,When\nR-9,Register row,member-a01,2026-12-01\n")
    opts = {"id_column": "Ref", "kind": "document", "columns": {"Name": "title", "Owner": "author", "When": "created"}}
    r = adapters.get_adapter("csv_register").read(org / "registers" / "other.csv", opts, cfg)[0]
    assert r.id == "R-9" and r.fields["title"] == "Register row" and r.fields["created"] == "2026-12-01"


def test_export_json_adapter(org):
    cfg = config.load_config(org / "org.yaml")
    before = _hashes(org / "exports")
    opts = {"path": "exports/", "mapping": "exports/mapping.json"}
    recs = _by_id(adapters.get_adapter("export_json").read(org / "exports", opts, cfg))
    assert _hashes(org / "exports") == before and set(recs) == {"X-100", "X-101"}
    a, b = recs["X-100"], recs["X-101"]
    assert a.fields["genre"] == "reference" and a.fields["lifecycle"] == "approved"
    assert a.fields["domain"] == ["procurement", "finance"] and a.fields["provenance"] == "imported"
    assert b.fields["genre"] == "meeting" and ("derived_from", "X-100") in b.links
    assert validate.validate_fields(a.fields, a.kind, voc_of(cfg)) == []


def test_rdf_export_adapter(org):
    cfg = config.load_config(org / "org.yaml")
    mod = adapters.get_adapter("rdf_export")
    opts = {"path": "rdf-export/", "mapping": "rdf-export/mapping.json"}
    recs = _by_id(mod.read(org / "rdf-export", opts, cfg))
    assert recs["sub-1"].kind == "contribution" and recs["sub-1"].fields["review"] == "panel-007"
    f = recs["panel-007/member-d04/20261201T120000Z-follow-up"]
    assert f.fields["author"] == "member-d04" and f.fields["review"] == "panel-007"
    revs = mod.read_reviews(org / "rdf-export", opts, cfg)
    assert [r.id for r in revs] == ["panel-007"]
    runs = revs[0].runs
    assert set(runs) == {"run-1", "run-2"}
    assert {r["finding"]: r["mark"] for r in runs["run-2"]} == {"C-1": "still-true", "C-2": "changed"}


def test_review_folder_counts_a_copy_once(org):
    revs = reviews.read_folder(org / "reviews")
    assert revs[0].id == "quarterly-check" and revs[0].duplicates == {"2026-q3": 0, "2026-q4": 1}
    assert [r["finding"] for r in revs[0].runs["2026-q4"]] == ["F-01", "F-02", "F-04"]


# ---- 7. knowledge graph (stage 6) and the change query -------------------------------------------------------

def test_kg_build_has_typed_edges_only(org):
    cfg = cfg_of(org, **{"enabled: false\n    path: obsidian-vault/": "enabled: true\n    path: obsidian-vault/"})
    before = _hashes(org / "notes")
    res = kg.build(cfg, "test")
    assert _hashes(org / "notes") == before
    t, _ = tl.parse(res["text"])
    allowed = kg.allowed_predicates(cfg.base)
    assert {p for _s, p, _o in t} <= allowed
    ns = cfg.base
    types = {(s, o) for s, p, o in t if p == config.TYPE}
    assert sum(1 for s, o in types if o == ns + "Decision") == 3        # two register rows + one Obsidian note
    assert sum(1 for s, o in types if o == ns + "Check") == 6           # q3: 3, q4: 3 (one copy dropped)
    assert any(p == ns + "supersedes" for _s, p, _o in t)
    assert any(p == ns + "partOfReview" and o == ns + "review-quarterly-check" for _s, p, o in t)
    assert any(o == config.ORG + "OrganizationalUnit" for _s, p, o in t if p == config.TYPE)
    assert any(p == config.ORG + "memberOf" for _s, p, _o in t)
    assert res["duplicate_findings"] == 1 and res["superseded_not_marked"] == []
    assert res["ok"] is True


def test_kg_reports_superseded_state_and_blocks(org):
    p = org / "notes" / "policies" / "2026-09-01-travel-policy.md"
    p.write_text(p.read_text().replace("lifecycle: superseded", "lifecycle: approved"))
    cfg = config.load_config(org / "org.yaml")
    assert kg.build(cfg, "t")["superseded_not_marked"] == ["policies/2026-09-01-travel-policy.md"]
    cfg = cfg_of(org, **{"blocking: none": "blocking: all"})
    assert kg.build(cfg, "t")["ok"] is False
    assert kg.main(["--config", str(org / "org.yaml"), "--out", str(org / "kg")]) == 1
    assert not (org / "kg" / "graph.ttl").exists()


def test_change_query_between_two_runs(org, capsys):
    cfg = cfg_of(org, **{"enabled: false\n    path: rdf-export/": "enabled: true\n    path: rdf-export/"})
    assert kg.main(["--config", str(org / "org.yaml"), "--build-id", "t1"]) == 0
    graph = org / "kg" / "graph.ttl"
    t, _ = tl.parse(graph.read_text())
    res = changes.compare(changes.runs_of(t, cfg.base, "quarterly-check"), "2026-q3", "2026-q4")
    assert res["changed"] == [{"finding": "F-02", "from": "still-true", "to": "changed"}]
    assert res["unchanged"] == ["F-01"]
    assert res["added"] == [{"finding": "F-04", "mark": "could-not-recheck"}]
    assert res["dropped"] == [{"finding": "F-03", "mark": "still-true"}]
    other = changes.compare(changes.runs_of(t, cfg.base, "panel-007"), "run-1", "run-2")
    assert other["changed"] == [{"finding": "C-2", "from": "still-true", "to": "changed"}]
    assert changes.main(["--graph", str(graph), "--review", "quarterly-check", "--from", "2026-q3",
                         "--to", "2026-q4"]) == 0
    assert "changed  F-02: still-true -> changed" in capsys.readouterr().out
    assert changes.main(["--graph", str(graph), "--review", "quarterly-check", "--from", "2026-q1",
                         "--to", "2026-q4"]) == 2


def test_kg_refuses_output_inside_a_source(org):
    assert kg.main(["--config", str(org / "org.yaml"), "--out", str(org / "notes" / "kg")]) == 2


# ---- 8. backtest, progressive blocking, shadow ----------------------------------------------------------------

def test_backtest_verdicts_and_no_values(org, tmp_path):
    out = tmp_path / "bt"
    assert backtest.main(["--config", str(org / "org.yaml"), "--out", str(out)]) == 0
    rep = json.loads((out / "backtest.json").read_text())
    v = rep["verdicts"]
    assert v["doc-title"] == "NOISY" and v["doc-created"] == "NOISY" and v["doc-genre"] == "NOISY"
    assert v["doc-lifecycle"] == "CLEAN" and v["check-mark"] == "CLEAN"
    assert v["doc-domain"] == "REAL"                     # 2026-12 note still uses a term outside the vocabulary
    st = rep["rules"]["doc-title"]
    assert st["failed"] == 2 and st["legacy"] == 2 and st["cutoff"] == "2026-09"
    assert st["by_month"] == {"2025-03": 1, "2025-05": 1} and st["by_folder"] == {"markdown:legacy": 2}
    assert set(st["by_author"]) == {"member-a01", "member-b02"}
    assert "doc-lifecycle" in rep["suggested_blocking"] and "doc-title" not in rep["suggested_blocking"]
    assert {"signature": "doc-title | title | missing", "count": 2} in rep["top_signatures"]
    text = (out / "backtest.json").read_text() + (out / "backtest.md").read_text()
    assert "catering" not in text and "suppliers" not in text           # values never appear
    assert backtest.main(["--config", str(org / "org.yaml"), "--out", str(org / "notes" / "bt")]) == 2


def test_backtest_classifier_rules():
    from collections import Counter
    assert backtest.classify(Counter(), [], None)["verdict"] == "CLEAN"
    assert backtest.classify(Counter({"2026-09": 4}), ["2025-01-01"] * 30, None)["verdict"] == "NOISY"
    assert backtest.classify(Counter({"2026-09": 4}), ["2025-01-01"] * 30 + ["2026-10-01"], None)["verdict"] == "NOISY"
    assert backtest.classify(Counter({"2026-09": 4}), ["2025-01-01"] * 5 + ["2026-10-01"] * 2, None)["verdict"] == "REAL"
    assert backtest.classify(Counter(), ["2025-01-01"], None)["verdict"] == "REAL"       # never passes
    assert backtest.classify(Counter(), ["2025-01-01", None], "2026-01-01")["verdict"] == "REAL"
    assert backtest.classify(Counter(), ["2025-01-01"], "2026-01-01")["verdict"] == "NOISY"


def _rec(day, **fields):
    base = {"title": "t", "author": "member-a01", "created": day, "genre": "note", "lifecycle": "draft"}
    base.update(fields)
    return adapters.Record(id=f"n-{day}-{len(fields)}", kind="document", fields=base, adapter="markdown",
                           location=f"notes/{day}.md")


def test_shadow_ledger_readiness_and_setting(org):
    cfg = cfg_of(org, **{"blocking: none": "blocking: [doc-lifecycle]"})
    ledger = shadow.ledger_path(cfg)
    days = ["2026-12-10", "2026-12-11", "2026-12-12"]
    recs = [_rec(d) for d in days] + [_rec("2026-12-11", genre="poem"), _rec("2025-01-01", title=None)]
    for d in days:
        assert shadow.record_day(cfg, recs, d) == "recorded"
    assert shadow.record_day(cfg, recs, "2026-12-12") == "already recorded"       # append-only, rerun-safe
    rows = shadow.read_ledger(ledger)
    assert len(rows) == 3 * len(validate.active_rules(cfg.facets))
    res = shadow.readiness(rows, 3)
    assert res["doc-title"]["ready"] is True                                       # the 2025 note is not "new"
    assert res["doc-genre"] == {"ready": False, "clean_days": 1}                   # 12-11 had a violation
    assert res["decision-decided-by"]["ready"] is False                            # nothing to check: no evidence
    assert shadow.readiness(rows, 3, allow_empty=True)["decision-decided-by"]["ready"] is True
    setting = shadow.blocking_setting(cfg.blocking, [k for k, v in res.items() if v["ready"]])
    assert setting.startswith("validation:\n  blocking: [doc-lifecycle, ") and "doc-title" in setting
    assert shadow.blocking_setting("all", ["doc-title"]) == "validation:\n  blocking: all"
    assert shadow.main(["ready", "--config", str(org / "org.yaml")]) == 0


def test_shadow_cli_record(org, capsys):
    assert shadow.main(["record", "--config", str(org / "org.yaml"), "--day", "2026-12-02"]) == 0
    rows = shadow.read_ledger(shadow.ledger_path(config.load_config(org / "org.yaml")))
    title = [r for r in rows if r["rule"] == "doc-title"][0]
    assert title["checked"] == 2 and title["violations"] == 0         # the meeting note and the D-002 row
