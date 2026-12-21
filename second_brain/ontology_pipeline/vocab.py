"""Pipeline stages 1, 3 and 4: compile the vocabulary into one SKOS file.

Three inputs, all plain files that the organisation owns:

  * ontology.example.json (or the organisation's copy): the facets, their values with definitions, and the
    optional `thesaurus` block per facet (preferred label, alternative labels, scope note);
  * a glossary (CSV or YAML) with the organisation's own terms. They fill the `domain` facet;
  * the lexicon (optional): the named entities. They become the `entity` facet.

Each facet is one skos:ConceptScheme. Each value is one skos:Concept with a preferred label, a notation (the
value as written in front matter), a definition, and alternative labels and a scope note where given. Glossary
terms can also have broader, related and outside mapping links. Identifiers never change: a new spelling is an
alternative label, never a new concept.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from . import turtle_lite as tl
from . import yaml_lite
from .config import (DCT, OWL, RDFS, SKOS, TYPE, XSD, OrgConfig, concept_iri, norm_label)
from .._vault import load_lexicon

_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
_IRI_RE = re.compile(r"https?://[^\s<>\"{}|\\^`]+$")


class GlossaryError(ValueError):
    pass


def _split(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split("|") if x.strip()]


def read_glossary(path) -> list[dict]:
    """Rows of a glossary file (CSV, or YAML with a top-level `terms:` mapping)."""
    path = Path(path)
    if path.suffix.lower() in (".yaml", ".yml"):
        data = yaml_lite.loads(path.read_text(encoding="utf-8"))
        rows = []
        for tid, body in (data.get("terms") or {}).items():
            rows.append({"id": tid, **(body or {})})
        return rows
    with open(path, encoding="utf-8", newline="") as f:
        return [dict(r) for r in csv.DictReader(f)]


def glossary_triples(rows: list[dict], cfg: OrgConfig) -> list:
    """SKOS triples for the glossary terms, in the domain scheme. Every problem is reported at once."""
    errs, ids, pref = [], {}, {}
    for n, r in enumerate(rows, 2):
        tid = str(r.get("id") or "").strip()
        if not _ID_RE.fullmatch(tid):
            errs.append(f"row {n}: id {tid!r} must be lower case letters, digits and '-'")
            continue
        if tid in ids:
            errs.append(f"row {n}: id {tid!r} is used twice")
        if not str(r.get("pref_label") or "").strip():
            errs.append(f"row {n}: {tid} has no pref_label")
        if not str(r.get("definition") or "").strip():
            errs.append(f"row {n}: {tid} has no definition")
        lang = str(r.get("lang") or "").strip() or cfg.lang
        key = (norm_label(r.get("pref_label") or ""), lang)
        if key in pref:
            errs.append(f"row {n}: pref_label {r.get('pref_label')!r} is also the label of {pref[key]}")
        pref[key] = tid
        ids[tid] = r
    for tid, r in ids.items():
        lang = str(r.get("lang") or "").strip() or cfg.lang
        for alt in _split(r.get("alt_labels")):
            other = pref.get((norm_label(alt), lang))
            if other and other != tid:
                errs.append(f"{tid}: alt label {alt!r} is the pref_label of {other}")
        for col in ("broader", "related"):
            for ref in _split(r.get(col)):
                if ref not in ids:
                    errs.append(f"{tid}: {col} {ref!r} is not a glossary id")
        for col in ("exact_match", "close_match"):
            for iri in _split(r.get(col)):
                if not _IRI_RE.match(iri):
                    errs.append(f"{tid}: {col} {iri!r} is not a full http(s) IRI")
    # no cycles in broader
    for tid in ids:
        seen, cur = set(), tid
        while cur:
            if cur in seen:
                errs.append(f"{tid}: broader links form a cycle")
                break
            seen.add(cur)
            b = _split(ids.get(cur, {}).get("broader"))
            cur = b[0] if b else None
    if errs:
        raise GlossaryError("; ".join(errs))
    scheme = cfg.base + "scheme-domain"
    out = []
    for tid, r in ids.items():
        c = concept_iri(cfg.base, "domain", tid)
        lang = str(r.get("lang") or "").strip() or cfg.lang
        out += [(c, TYPE, SKOS + "Concept"), (c, SKOS + "inScheme", scheme),
                (c, SKOS + "prefLabel", tl.Literal(str(r["pref_label"]).strip(), lang)),
                (c, SKOS + "notation", tl.Literal(tid)),
                (c, SKOS + "definition", tl.Literal(str(r["definition"]).strip(), lang))]
        out += [(c, SKOS + "altLabel", tl.Literal(a, lang)) for a in _split(r.get("alt_labels"))]
        if str(r.get("scope_note") or "").strip():
            out.append((c, SKOS + "scopeNote", tl.Literal(str(r["scope_note"]).strip(), lang)))
        broader = _split(r.get("broader"))
        if broader:
            for b in broader:
                bi = concept_iri(cfg.base, "domain", b)
                out += [(c, SKOS + "broader", bi), (bi, SKOS + "narrower", c)]
        else:
            out += [(c, SKOS + "topConceptOf", scheme), (scheme, SKOS + "hasTopConcept", c)]
        for rel in _split(r.get("related")):
            ri = concept_iri(cfg.base, "domain", rel)
            out += [(c, SKOS + "related", ri), (ri, SKOS + "related", c)]
        out += [(c, SKOS + "exactMatch", i) for i in _split(r.get("exact_match"))]
        out += [(c, SKOS + "closeMatch", i) for i in _split(r.get("close_match"))]
    return out


def _scheme(cfg: OrgConfig, facet: str, label: str, definition: str, where: str) -> list:
    s = cfg.base + "scheme-" + facet
    out = [(s, TYPE, SKOS + "ConceptScheme"), (s, SKOS + "prefLabel", tl.Literal(label, "en")),
           (s, SKOS + "notation", tl.Literal(facet)), (s, DCT + "creator", cfg.homepage),
           (s, OWL + "versionInfo", tl.Literal(cfg.version)),
           (s, DCT + "modified", tl.Literal(cfg.version_date, None, XSD + "date"))]
    if definition:
        out.append((s, SKOS + "definition", tl.Literal(definition, "en")))
    if where:
        out.append((s, RDFS + "comment", tl.Literal(where, "en")))
    return out


def facet_triples(cfg: OrgConfig, facet: str, spec: dict) -> list:
    """One facet of the ontology JSON as a scheme with one top concept for each value."""
    label = facet.replace("-", " ").capitalize()
    out = _scheme(cfg, facet, label, spec.get("definition", ""), spec.get("where", ""))
    s = cfg.base + "scheme-" + facet
    thes = spec.get("thesaurus") or {}
    for value, definition in (spec.get("values") or {}).items():
        c = concept_iri(cfg.base, facet, value)
        t = thes.get(value) or {}
        out += [(c, TYPE, SKOS + "Concept"), (c, SKOS + "inScheme", s), (c, SKOS + "topConceptOf", s),
                (s, SKOS + "hasTopConcept", c),
                (c, SKOS + "prefLabel", tl.Literal(t.get("pref_label") or value.replace("-", " "), "en")),
                (c, SKOS + "notation", tl.Literal(value)),
                (c, SKOS + "definition", tl.Literal(str(definition), "en"))]
        out += [(c, SKOS + "altLabel", tl.Literal(a, "en")) for a in t.get("alt_labels", [])]
        if t.get("scope_note"):
            out.append((c, SKOS + "scopeNote", tl.Literal(t["scope_note"], "en")))
    return out


def lexicon_triples(cfg: OrgConfig) -> list:
    s = cfg.base + "scheme-entity"
    out = _scheme(cfg, "entity", "Entity", "The named things that notes cover: people, organisations, places, "
                  "projects and topics.", "front matter `entity:` (a list)")
    for e in load_lexicon(cfg.lexicon):
        c = concept_iri(cfg.base, "entity", e["name"])
        out += [(c, TYPE, SKOS + "Concept"), (c, SKOS + "inScheme", s), (c, SKOS + "topConceptOf", s),
                (s, SKOS + "hasTopConcept", c), (c, SKOS + "prefLabel", tl.Literal(e["name"], "en")),
                (c, SKOS + "notation", tl.Literal(e["name"])),
                (c, SKOS + "definition", tl.Literal(e.get("description") or f"A {e['subtype']} in the lexicon.", "en")),
                (c, DCT + "type", tl.Literal(e["subtype"]))]
        out += [(c, SKOS + "altLabel", tl.Literal(a, "en")) for a in e.get("aliases", [])]
    return out


def compile_vocabulary(cfg: OrgConfig) -> list:
    """Every SKOS triple of the organisation's vocabulary, in a stable order."""
    spec = json.loads(Path(cfg.ontology).read_text(encoding="utf-8"))
    facets = spec.get("facets") or {}
    out = []
    for facet in cfg.facets:
        if facet == "entity":
            out += lexicon_triples(cfg)
        elif facet == "domain":
            dspec = dict(facets.get("domain") or {})
            if cfg.domain_source == "glossary":
                dspec["values"], dspec["thesaurus"] = {}, {}
            out += facet_triples(cfg, "domain", dspec)
            if cfg.glossary and cfg.domain_source in ("glossary", "both"):
                out += glossary_triples(read_glossary(cfg.glossary), cfg)
        elif facet in facets:
            out += facet_triples(cfg, facet, facets[facet])
        else:
            raise GlossaryError(f"facet {facet!r} is not in {Path(cfg.ontology).name}")
    return out
