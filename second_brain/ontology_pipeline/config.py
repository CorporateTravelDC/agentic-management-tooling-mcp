"""Shared constants and helpers for the ontology pipeline (stdlib only).

One place for: the standard namespaces, the facets and their front-matter keys, the `org.yaml` loader with its
checks, the token substitution for templates, and the vocabulary index that resolves a front-matter value
("decision record", "decision-record" or an alternative label) to one concept IRI.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import turtle_lite as tl
from . import yaml_lite

PACKAGE_DIR = Path(__file__).resolve().parent
SECOND_BRAIN_DIR = PACKAGE_DIR.parent
DEFAULT_ONTOLOGY = SECOND_BRAIN_DIR / "ontology.example.json"

RDF = tl.RDF
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
OWL = "http://www.w3.org/2002/07/owl#"
XSD = tl.XSD
SKOS = "http://www.w3.org/2004/02/skos/core#"
DCT = "http://purl.org/dc/terms/"
PROV = "http://www.w3.org/ns/prov#"
ORG = "http://www.w3.org/ns/org#"
ADMS = "http://www.w3.org/ns/adms#"
SH = "http://www.w3.org/ns/shacl#"
TYPE = RDF + "type"

STD_PREFIXES = {"rdf": RDF, "rdfs": RDFS, "owl": OWL, "xsd": XSD, "skos": SKOS, "dct": DCT, "prov": PROV,
                "org": ORG, "adms": ADMS, "sh": SH}

# Facets that become SKOS concept schemes, and the front-matter key that takes a value from each.
# "entity" comes from the lexicon (second_brain/lexicon.example.json), the others from ontology.example.json.
SCHEME_FACETS = ["domain", "genre", "lifecycle", "provenance", "sensitivity", "review-mark", "entity"]
FACET_KEY = {"domain": "domain", "genre": "genre", "lifecycle": "lifecycle", "provenance": "provenance",
             "sensitivity": "sensitivity", "review-mark": "mark", "entity": "entity"}
REQUIRED_FACETS = {"genre", "lifecycle", "review-mark"}

_PREFIX_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")


class ConfigError(ValueError):
    pass


@dataclass
class OrgConfig:
    path: Path
    name: str
    homepage: str
    base: str
    prefix: str
    languages: list[str]
    facets: list[str]
    ontology: Path
    lexicon: Path | None
    glossary: Path | None
    domain_source: str
    version: str
    version_date: str
    blocking: object            # "none", "all" or a list of rule ids
    schema_since: str | None
    ready_days: int
    review: dict
    retention: dict
    storage: dict
    adapters: dict
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def root(self) -> Path:
        return self.path.resolve().parent

    def resolve(self, rel) -> Path | None:
        if not rel:
            return None
        p = Path(str(rel))
        return p if p.is_absolute() else (self.root / p)

    @property
    def lang(self) -> str:
        return self.languages[0]

    def prefixes(self) -> dict[str, str]:
        return {self.prefix: self.base, **STD_PREFIXES}

    def storage_path(self, key: str, default: str) -> Path:
        return self.resolve(self.storage.get(key) or default)


def _blocking(value, errs: list[str]):
    if value is None or value == "none" or value is False:
        return "none"
    if value == "all":
        return "all"
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    errs.append("validation.blocking must be none, all or a list of rule ids")
    return "none"


def load_config(path) -> OrgConfig:
    """Read and check org.yaml. Every problem is reported at once."""
    path = Path(path)
    raw = yaml_lite.loads(path.read_text(encoding="utf-8"))
    errs: list[str] = []
    org = raw.get("organisation") or {}
    ns = raw.get("namespace") or {}
    name, home = org.get("name"), org.get("homepage")
    base, prefix = ns.get("base"), ns.get("prefix")
    if not name:
        errs.append("organisation.name is missing")
    if not (isinstance(home, str) and re.match(r"https?://[^\s<>\"]+$", home)):
        errs.append("organisation.homepage must be an http(s) URL")
    if not (isinstance(base, str) and re.match(r"https?://[^\s<>\"]+[/#]$", base)):
        errs.append("namespace.base must be an http(s) IRI that ends with '/' or '#'")
    if not (isinstance(prefix, str) and _PREFIX_RE.fullmatch(prefix)) or prefix in STD_PREFIXES:
        errs.append("namespace.prefix must be letters, digits, '-' or '_', start with a letter, "
                    "and not be a standard prefix")
    langs = raw.get("languages") or ["en"]
    if isinstance(langs, str):
        langs = [langs]
    if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*", x) for x in langs):
        errs.append("languages must be BCP 47 tags")
    facets = raw.get("facets") or [f for f in SCHEME_FACETS if f != "entity"]
    unknown = [f for f in facets if f not in SCHEME_FACETS]
    if unknown:
        errs.append(f"facets not in the starter set: {unknown}")
    missing = sorted(REQUIRED_FACETS - set(facets))
    if missing:
        errs.append(f"facets that the schema needs are missing: {missing}")
    version = str(raw.get("version") or "0.1.0")
    vdate = str(raw.get("version_date") or "")
    if not _VERSION_RE.fullmatch(version):
        errs.append("version must be MAJOR.MINOR.PATCH")
    if not _DATE_RE.fullmatch(vdate):
        errs.append("version_date must be YYYY-MM-DD (the tools never read the clock for it)")
    val = raw.get("validation") or {}
    blocking = _blocking(val.get("blocking", "none"), errs)
    since = val.get("schema_since")
    if since is not None and not _DATE_RE.fullmatch(str(since)):
        errs.append("validation.schema_since must be YYYY-MM-DD")
    ready_days = val.get("ready_days", 3)
    if not isinstance(ready_days, int) or ready_days < 1:
        errs.append("validation.ready_days must be a whole number of 1 or more")
    dsrc = raw.get("domain_source", "glossary")
    if dsrc not in ("glossary", "ontology", "both"):
        errs.append("domain_source must be glossary, ontology or both")
    cfg_root = path.resolve().parent

    def rel(v):
        if not v:
            return None
        p = Path(str(v))
        return p if p.is_absolute() else cfg_root / p
    ontology = rel(raw.get("ontology")) or DEFAULT_ONTOLOGY
    if not ontology.is_file():
        errs.append(f"ontology file not found: {raw.get('ontology')}")
    lexicon = rel(raw.get("lexicon"))
    if "entity" in facets and not (lexicon and lexicon.is_file()):
        errs.append("facet entity needs a lexicon file (lexicon:)")
    glossary = rel(raw.get("glossary"))
    if glossary and not glossary.is_file():
        errs.append(f"glossary file not found: {raw.get('glossary')}")
    if errs:
        raise ConfigError("; ".join(errs))
    return OrgConfig(path=path, name=str(name), homepage=home, base=base, prefix=prefix, languages=langs,
                     facets=[f for f in SCHEME_FACETS if f in facets], ontology=ontology, lexicon=lexicon,
                     glossary=glossary, domain_source=dsrc, version=version, version_date=vdate,
                     blocking=blocking, schema_since=str(since) if since else None, ready_days=ready_days,
                     review=raw.get("review") or {}, retention=raw.get("retention") or {},
                     storage=raw.get("storage") or {}, adapters=raw.get("adapters") or {}, raw=raw)


def substitute(text: str, cfg: OrgConfig, extra: dict[str, str] | None = None) -> str:
    """Replace the {{TOKEN}} placeholders of a template. An unknown token is an error."""
    values = {"NS": cfg.base, "PREFIX": cfg.prefix, "ORG_NAME": tl.escape(cfg.name), "ORG_HOME": cfg.homepage,
              "LANG": cfg.lang, "VERSION": cfg.version, "VERSION_DATE": cfg.version_date, **(extra or {})}

    def rep(m):
        key = m.group(1)
        if key not in values:
            raise ConfigError(f"template token {{{{{key}}}}} has no value")
        return values[key]
    return re.sub(r"\{\{([A-Za-z_:-]+)\}\}", rep, text)


def prefix_block(prefixes: dict[str, str]) -> str:
    return "".join(f"@prefix {p}: <{n}> .\n" for p, n in prefixes.items())


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def short_hash(text: str, n: int = 10) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def slug(text, limit: int = 60) -> str:
    return tl.local_name(str(text).strip().lower(), limit)


def norm_label(text) -> str:
    return re.sub(r"[\s_-]+", " ", str(text).strip().lower())


def concept_iri(base: str, facet: str, value) -> str:
    return f"{base}{facet}-{slug(value)}"


class Vocabulary:
    """The organisation's compiled SKOS vocabulary, indexed for lookup by facet and label."""

    def __init__(self, triples, base: str):
        self.triples = triples
        self.base = base
        self.scheme_of_facet: dict[str, str] = {}
        self.concepts: dict[str, set[str]] = {}
        self.notation: dict[str, str] = {}
        self._index: dict[str, dict[str, str]] = {}
        self.notation = {s: o.value for s, p, o in triples if p == SKOS + "notation" and isinstance(o, tl.Literal)}
        for s, p, o in triples:
            if p == TYPE and o == SKOS + "ConceptScheme" and s.startswith(base + "scheme-"):
                self.scheme_of_facet[s[len(base) + len("scheme-"):]] = s
        facet_of_scheme = {v: k for k, v in self.scheme_of_facet.items()}
        concept_set = {s for s, p, o in triples if p == TYPE and o == SKOS + "Concept"}
        for s, p, o in triples:
            if p == SKOS + "inScheme" and s in concept_set and o in facet_of_scheme:
                self.concepts.setdefault(facet_of_scheme[o], set()).add(s)
        for f in self.scheme_of_facet:
            self.concepts.setdefault(f, set())
        facet_of_concept = {c: f for f, cs in self.concepts.items() for c in cs}
        # notation first, then preferred labels, then alternative labels: the first claim of a label wins
        for pred in (SKOS + "notation", SKOS + "prefLabel", SKOS + "altLabel"):
            for s, p, o in sorted(triples, key=lambda t: (t[0], str(t[2]))):
                if p == pred and s in facet_of_concept and isinstance(o, tl.Literal):
                    self._index.setdefault(facet_of_concept[s], {}).setdefault(norm_label(o.value), s)

    @classmethod
    def load(cls, path, base: str) -> "Vocabulary":
        return cls(tl.parse(Path(path).read_text(encoding="utf-8"))[0], base)

    def has_facet(self, facet: str) -> bool:
        return facet in self.scheme_of_facet

    def resolve(self, facet: str, value) -> str | None:
        """The concept IRI for a front-matter value in one facet, or None."""
        if value is None:
            return None
        v = str(value).strip()
        if v in self.concepts.get(facet, ()):
            return v
        return self._index.get(facet, {}).get(norm_label(v))

    def concept_list(self, facet: str) -> list[str]:
        return sorted(self.concepts.get(facet, ()))
