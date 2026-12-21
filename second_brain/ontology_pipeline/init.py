"""Write an organisation's own vocabulary, schema and ontology from org.yaml and the templates.

    python -m second_brain.ontology_pipeline.init --config org.yaml

Output, in `<storage.build>/<version>/` (default `build/<version>/`):

    vocab.ttl     stages 1, 3, 4: SKOS, one scheme per facet, glossary terms in `domain`, lexicon in `entity`
    mapping.ttl   stage 2: the front-matter crosswalk to Dublin Core Terms, PROV-O and ADMS
    shapes.ttl    stage 2: the SHACL shapes (the twin of validate.RULES)
    core.ttl      stage 5: the OWL core, with the organisation's namespace and ontological commitment
    INIT.json     the input hashes and the counts

Create-only, as in the rest of second_brain: a file that already exists with the same bytes is left alone; a file
that would change is refused. A changed vocabulary or ontology is a new version: change `version` in org.yaml.
Same input, same output: the only date is `version_date` from org.yaml.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from . import turtle_lite as tl
from .config import (PACKAGE_DIR, ConfigError, OrgConfig, Vocabulary, load_config, prefix_block, sha256_file,
                     substitute)
from . import vocab as vc

TEMPLATES = PACKAGE_DIR / "templates"


class InitError(RuntimeError):
    pass


def render_template(name: str, cfg: OrgConfig, vocab_triples=None) -> str:
    """One template as Turtle text for this organisation (with the prefix lines), parsed once to prove it."""
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        m = re.search(r"#\s*facet=([a-z-]+)\s*$", line)
        if m and m.group(1) not in cfg.facets:
            continue
        lines.append(line)
    text = "\n".join(lines) + "\n"
    extra = {}
    if "{{IN:" in text:
        voc = Vocabulary(vocab_triples, cfg.base) if vocab_triples is not None else None
        for facet in set(re.findall(r"\{\{IN:([a-z-]+)\}\}", text)):
            concepts = voc.concept_list(facet) if voc else []
            extra[f"IN:{facet}"] = " ".join(tl.term_text(c, cfg.prefixes()) for c in concepts)
    body = substitute(text, cfg, extra)
    out = prefix_block(cfg.prefixes()) + "\n" + body
    tl.parse(out)
    return out


def build_dir(cfg: OrgConfig) -> Path:
    return cfg.storage_path("build", "build/") / cfg.version


def render_all(cfg: OrgConfig) -> dict[str, str]:
    vt = vc.compile_vocabulary(cfg)
    header = [f"# {cfg.name}: vocabulary {cfg.version} ({cfg.version_date}), compiled by "
              "second_brain.ontology_pipeline.init. Edit the inputs, not this file."]
    return {
        "vocab.ttl": tl.serialize(vt, cfg.prefixes(), header),
        "mapping.ttl": render_template("mapping.ttl.tmpl", cfg),
        "shapes.ttl": render_template("shapes.ttl.tmpl", cfg, vt),
        "core.ttl": render_template("core.ttl.tmpl", cfg),
    }


def _write_create_only(path: Path, text: str) -> str:
    data = text.encode("utf-8")
    if path.exists():
        if path.read_bytes() == data:
            return "unchanged"
        raise InitError(f"{path} exists with other content: change `version` in org.yaml for a new version")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return "written"


def init(cfg: OrgConfig) -> dict:
    files = render_all(cfg)
    out = build_dir(cfg)
    inputs = {"org.yaml": sha256_file(cfg.path), "ontology": sha256_file(cfg.ontology)}
    if cfg.glossary:
        inputs["glossary"] = sha256_file(cfg.glossary)
    if cfg.lexicon:
        inputs["lexicon"] = sha256_file(cfg.lexicon)
    for name in ("core.ttl.tmpl", "shapes.ttl.tmpl", "mapping.ttl.tmpl"):
        inputs[f"templates/{name}"] = sha256_file(TEMPLATES / name)
    voc = Vocabulary(tl.parse(files["vocab.ttl"])[0], cfg.base)
    report = {"organisation": cfg.name, "namespace": cfg.base, "prefix": cfg.prefix, "version": cfg.version,
              "version_date": cfg.version_date, "facets": cfg.facets,
              "concepts": {f: len(voc.concept_list(f)) for f in cfg.facets}, "inputs": inputs, "files": {}}
    status = {}
    for name, text in files.items():
        status[name] = _write_create_only(out / name, text)
        report["files"][name] = sha256_file(out / name)
    status["INIT.json"] = _write_create_only(out / "INIT.json", json.dumps(report, indent=1, sort_keys=True) + "\n")
    report["status"] = status
    report["out"] = str(out)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write the organisation's vocabulary, schema and ontology.")
    ap.add_argument("--config", required=True, help="org.yaml")
    a = ap.parse_args(argv)
    try:
        rep = init(load_config(a.config))
    except (ConfigError, vc.GlossaryError, InitError, tl.TurtleError) as e:
        print(f"init: {e}", file=sys.stderr)
        return 2
    print(f"init: {rep['organisation']} {rep['version']} -> {rep['out']}")
    for name, st in rep["status"].items():
        print(f"  {name:12} {st}")
    print("  concepts: " + ", ".join(f"{k} {v}" for k, v in rep["concepts"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
