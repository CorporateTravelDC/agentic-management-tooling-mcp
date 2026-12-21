# ontology_pipeline: the six stages over a plain-file second brain

This sub-package turns a folder of notes into a governed knowledge system for any organisation: a small office, a
family office, a practice or a team. It follows the six stages of the Ontology Pipeline that Jessica Talisman
describes in "Ontology" (Intentional Arrangement, Substack): controlled vocabulary, metadata schema, taxonomy,
thesaurus, ontology and knowledge graph. This code is an independent implementation. It cites the article and
does not copy it.

Everything is Python standard library only (3.11 or newer). The record is plain files: Markdown, CSV, JSON and
Turtle. No tool calls a third-party service, and there is no telemetry. rdflib, pyshacl and a triplestore are
optional extras. You never need them.

Start with [QUICKSTART.md](QUICKSTART.md) (about 15 minutes). The full design is in [SPEC.md](SPEC.md).

## Why a sub-package

The name says what it is: the Ontology Pipeline, stage by stage. The modules beside it (`graph.py`,
`link_pass.py`, `reconcile.py`, `remember.py`) work on one person's vault and stay exactly as they are. This
folder adds an optional, organisation-level layer on top of the same vault, so it sits in its own folder with its
own README, and nothing in the parent package imports it.

## What you get

| File | What it does |
|---|---|
| `org.yaml` (in `example/`) | The one file that makes it an organisation's own: name, namespace, languages, facets, review cadence, storage, adapters |
| `init.py` | Writes the organisation's vocabulary, schema and ontology into `build/<version>/`. Create-only. |
| `vocab.py` | Stages 1, 3, 4: compiles `../ontology.example.json`, the glossary and `../lexicon.example.json` into one SKOS file |
| `templates/mapping.ttl.tmpl` | Stage 2: front-matter keys to Dublin Core Terms, PROV-O and ADMS |
| `templates/shapes.ttl.tmpl` | Stage 2: the SHACL shapes (the specification) |
| `validate.py` | Stage 2: the stdlib twin of the shapes; non-blocking by default; progressive blocking by rule |
| `backtest.py` | Runs the validator over every existing note, read-only, and gives each rule a verdict: CLEAN, NOISY or REAL |
| `shadow.py` | Counts live violations per rule each day and lists the rules that are READY to block |
| `templates/core.ttl.tmpl` | Stage 5: the OWL core, with the ontological commitment |
| `kg.py` | Stage 6: builds `kg/graph.ttl` with typed edges only |
| `changes.py` | Stage 6: "what changed between two review runs", a query in pure Python |
| `reviews.py` | Reads review folders: one CSV file for each run |
| `adapters/` | Five read-only adapters (below) |
| `turtle_lite.py`, `yaml_lite.py` | Small, strict readers and writers for the Turtle and YAML subsets that these tools use |
| `example/` | The fictional Example Organisation: the worked example and the test fixtures |

## What it reuses from second_brain

| Reused | How |
|---|---|
| `_vault.py` | Front matter (`parse_front_matter`), the file walk (`iter_notes`), note ids, wikilinks and the lexicon reader |
| `graph.py` | `build_graph` gives the typed edges between notes (`links_to`, `derived_from`, `corrects`, `summarises`) for the Markdown and Obsidian adapters |
| `ontology.example.json` | The facet values and definitions. Version 1.1 adds values and the optional `thesaurus` block; every 1.0 key and value is unchanged |
| `lexicon.example.json` | The entities become the `entity` facet |
| conventions | stdlib only, create-only writes, read-only against the vault, output never inside the vault, synthetic tests |

## The front-matter keys

The keys are the ones that `remember.py` already writes, plus a few for organisations. All are optional except where
the schema says so.

| Key | Means (RDF) | Rule id | Notes |
|---|---|---|---|
| `title` | `dct:title` | `doc-title` | one; required |
| `author` (alias `creator`) | `dct:creator`, `prov:wasAttributedTo` | `doc-author` | a member identifier, never an email address |
| `author_kind` | (sets the agent class) | | `human` or `agent`, as `remember.py` writes it |
| `created` (alias `date`) | `dct:created` | `doc-created` | YYYY-MM-DD or an ISO date-time; required |
| `modified` | `dct:modified` | `doc-modified` | |
| `genre` | `dct:type` | `doc-genre` | one value of the genre facet; required |
| `lifecycle` (alias `status`) | `adms:status` | `doc-lifecycle` | one value of the lifecycle facet; required |
| `provenance` | `authorKind` | `doc-provenance` | person, team, AI agent or import (1.0: human, agent, imported, reviewed, unreviewed) |
| `sensitivity` | `dct:accessRights` | `doc-sensitivity` | public, internal, confidential, restricted |
| `domain` (alias `subject`) | `dct:subject` | `doc-domain` | glossary terms; an unknown value is a Warning |
| `entity` | `dct:relation` | `doc-entity` | lexicon names; an unknown value is a Warning |
| `source` | `dct:source` | | a URL, or a short text |
| `supersedes` | `supersedes` | `doc-supersedes` | the older document must have lifecycle `superseded` (kg.py reports it) |
| `derived_from` | `prov:wasDerivedFrom` | `doc-derived-from` | |
| `review` (alias `council`) | `partOfReview` | `contribution-review` | makes the note a Contribution |
| `decided_by` | `decidedBy` | `decision-decided-by` | for decision records |
| `published` | `dct:issued` | `publication-issued` | makes the note a Publication, which must be `public` |
| `team` | `org:memberOf` on the author | | |
| `language` | `dct:language` | `doc-language` | |
| `kind` | (record kind) | | document, contribution, decision or publication; else inferred |

## Adapters

Each adapter is optional, reads its source and never writes to it. Turn one on in `org.yaml` under `adapters:`.

### markdown (the default)

| Source | Record |
|---|---|
| file path, relative, without `.md` | `id` and `location` |
| front matter | fields, after the key aliases |
| `title`, else the file name | a name for link resolution |
| `[[wikilink]]` in the body (`graph.py` `links_to`) | link `references` (`dct:references`) |
| `## Provenance` lines (`derived_from`, `corrects:`, `summarises:`) | `prov:wasDerivedFrom`, `prov:wasRevisionOf`, `prov:wasDerivedFrom` |
| `supersedes`, `derived_from`, `review`, `decided_by` in front matter | links of the same name |

### obsidian

Everything in `markdown`, plus:

| Obsidian source | Record |
|---|---|
| `tags:` and inline `#tag` | `#facet/value` (for example `#genre/policy`) sets that facet when front matter has none; a flat `#tag` is a `domain` value (`flat_tags: domain`, or `ignore`) |
| `aliases:` | names for link resolution |
| `"[[Other note]]"` as a front-matter value | the note name, as a link |
| inline `key:: value` lines (Dataview style) | a field when front matter has none; `[[x]]` values become links |
| `[[Note\|alias]]`, `[[Note#Heading]]` | `references` to Note |
| `.obsidian/`, fenced code | never read |

### csv_register

| CSV | Record |
|---|---|
| `id_column` (default `id`) | `id`; without it `row-<n>` |
| each header (after the `columns` option, then the key aliases) | a field |
| a cell with `list_separator` (default `;`) | a list |
| `supersedes`, `derived_from`, `review`, `decided_by` | links |
| `<file>:row <n>` | `location` |

### export_json

A mapping file says where each field is. Example: `example/exports/mapping.json`.

| Source | Record |
|---|---|
| `records` (dotted path) | the list of records in each file |
| `id` path | `id` |
| each `fields` path (`a.b`, `a[]`, `a[].b`) | the field |
| `defaults` | a field when the source has no value |
| `values` | translation from the source wording to the organisation's vocabulary |
| `links` paths | links |

### rdf_export

For another system that already keeps review records as RDF. A mapping file names the source classes and
properties. Example: `example/rdf-export/mapping.json`.

| Source | Result |
|---|---|
| individuals of `classes.review` | reviews |
| individuals of `classes.contribution` | contributions (`part_of_review` -> `review`) |
| individuals of `classes.check` | run rows: finding, mark (via `marks`), date, checker, source |
| `finding_key` of the checked finding | the finding id |
| `run` of a check, else its date | the run id |
| files under `contributions.path` that match `pattern` | contributions with their front matter |

## Reviews

A review is a group activity on one question. A council (the participants read each other) and an arena (they
work blind until a person closes the round) are two kinds. Put each review in `reviews/<id>/review.md` and each
run in `reviews/<id>/runs/<run>.csv` with the columns `finding, statement, stated_in, source, mark, checked_on,
checked_by`. A mark is still true, changed or could not re-check. A change is not a refutation. A copy of a finding
counts once.

## Commands

All from the repository root:

```sh
python -m second_brain.ontology_pipeline.init      --config org.yaml
python -m second_brain.ontology_pipeline.validate  --config org.yaml
python -m second_brain.ontology_pipeline.backtest  --config org.yaml --out ~/sb-reports/backtest
python -m second_brain.ontology_pipeline.shadow    record --config org.yaml --day 2027-01-04
python -m second_brain.ontology_pipeline.shadow    ready  --config org.yaml
python -m second_brain.ontology_pipeline.kg        --config org.yaml --build-id 2027-01-04
python -m second_brain.ontology_pipeline.changes   --graph kg/graph.ttl --review quarterly-check --from 2026-q3 --to 2026-q4
```

## Tests

```sh
python -m pytest tests/test_ontology_pipeline.py
```

Every test copies `example/` into a temporary folder. All values are synthetic. To also check that no template or
example names your own deployment, list those words in a local file (one a line, never committed) and set
`ONTOLOGY_PIPELINE_DENYLIST=/path/to/that/file`.
