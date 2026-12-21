"""second_brain.ontology_pipeline: the six stages of the Ontology Pipeline over a plain-file second brain.

Stdlib only, plain files (Markdown, CSV, JSON, Turtle), read-only against every source. One org.yaml makes it an
organisation's own. See README.md, QUICKSTART.md and SPEC.md in this folder.

The stages follow Jessica Talisman, "Ontology" (Intentional Arrangement, Substack):
controlled vocabulary, metadata schema, taxonomy, thesaurus, ontology, knowledge graph.
"""

STAGES = (
    ("1", "controlled vocabulary", "vocab.py"),
    ("2", "metadata schema", "templates/mapping.ttl.tmpl, templates/shapes.ttl.tmpl, validate.py"),
    ("3", "taxonomy", "vocab.py (broader / narrower, top concepts)"),
    ("4", "thesaurus", "vocab.py (alternative labels, scope notes, related, outside mappings)"),
    ("5", "ontology", "templates/core.ttl.tmpl"),
    ("6", "knowledge graph", "kg.py, changes.py"),
)
