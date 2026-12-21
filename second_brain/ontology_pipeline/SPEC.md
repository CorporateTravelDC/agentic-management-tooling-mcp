# A general second brain for any organisation: specification

Status: draft specification with working reference code, 2026-12-21. Read [QUICKSTART.md](QUICKSTART.md) to try it.

## 1. Purpose

This is a plug-and-play second brain for one organisation. It keeps the organisation's notes, decisions, reviews
and sources as plain files on hardware that the organisation controls. It gives those files a governed vocabulary,
a metadata schema, a taxonomy, a thesaurus, an ontology and a knowledge graph. It builds them in that order, and it
keeps them current.

Configuration, not code, makes it the organisation's own. One file, `org.yaml`, holds the name, the namespace, the
languages, the facets, the review cadence, the storage paths and the sources. Nothing in the templates names a
particular organisation.

In scope:

- a vocabulary, a schema, a taxonomy, a thesaurus, an ontology and a knowledge graph;
- members (people, teams and AI agents) who write create-only, attributed contributions;
- group reviews with one mark for each re-checked finding, and a query for what changed;
- read-only adapters for the notes that the organisation already has;
- a backtest and a shadow period before any rule blocks.

Out of scope:

- live operations data (bookings, tickets, sensor feeds). Those stay in their own systems;
- publication. A person publishes. The tools only mark a document as a publication;
- any third-party service.

## 2. Who it is for

Any organisation that keeps knowledge in documents and makes decisions from them:

| Organisation | Typical first use |
|---|---|
| a small office | policies, procedures and a decision log that people can find and trust |
| a family office | decisions, advisers' reports, and which facts are still true |
| a practice (accounting, legal, medical administration) | procedures, client-facing references, review of facts that go out of date |
| a team inside a larger organisation | meeting notes, briefs, decision records, and AI-agent drafts kept apart until a person approves them |
| one person with a serious notebook | the same tools, with one member |

It runs on one small server or on a laptop. It needs no database and no cloud account.

## 3. Ontological commitment

The organisation agrees to use these terms in one meaning only. The statement is also in `core.ttl` (the
`dct:description` of the ontology), with the organisation's name.

1. A document is any note, file or register row that the organisation keeps.
2. A member is a person, a team or a software agent (for example an AI model).
3. A contribution is a document that one member adds, create-only and attributed. Nobody overwrites it.
4. A review is a group activity on one question, with named participants and a convener. A council (participants
   read each other) and an arena (participants work blind until the convener closes the round) are two kinds.
5. A contribution can state findings. A check re-reads the source of one finding in one review run. It gives one
   mark: still true, changed or could not re-check.
6. A change is not a refutation. A copy of a finding counts once.
7. A decision is a recorded choice that an accountable person or group made.
8. A publication is a document that the organisation released outside.
9. People decide and publish. A software agent drafts and checks. A person stays accountable for its output.
10. A term, a class or a property that a W3C or DCMI standard already names is reused. Every custom element has a
    label, a comment and a justification.

## 4. The six stages

The stages follow Jessica Talisman, "Ontology" (Intentional Arrangement, Substack). Each stage produces an asset
that can be used, tested and measured, and each prepares the next. The work is iterative, not a single pass.

| Stage | What the organisation does | Starter asset | Effort, first time | Effort, then |
|---|---|---|---|---|
| 1. Controlled vocabulary | List its own terms: one preferred label, a definition, a scope note. | `glossary.template.csv`; starter facets in `ontology.example.json` | 2 to 4 hours for 10 to 50 terms | 1 hour each quarter |
| 2. Metadata schema | Choose the front-matter keys and the required ones. Run the backtest. | `mapping.ttl`, `shapes.ttl`, `validate.py`, `backtest.py` | 1 hour | 15 minutes a week (shadow) |
| 3. Taxonomy | Put `broader` only where a term "is a kind of" another. | the `broader` column | 1 to 2 hours | with each new term |
| 4. Thesaurus | Add alternative labels, related terms and links to outside vocabularies. | `alt_labels`, `related`, `exact_match`, `close_match`; the `thesaurus` block | 1 hour | 15 minutes a week |
| 5. Ontology | Accept the core, or add a class for a question the vocabulary cannot answer. | `core.ttl` (8 classes, 9 properties) | none to accept; 2 to 4 hours for each new class | a review each half year |
| 6. Knowledge graph | Build the graph from the notes and the reviews. Ask questions of it. | `kg.py`, `changes.py` | minutes | minutes for each build |

### Stage 1: controlled vocabulary

The starter facets are:

| Facet | Values (starter) | Front-matter key |
|---|---|---|
| domain | empty: the organisation fills it from `glossary.csv` | `domain` |
| genre | policy, procedure, meeting note, decision record, brief, report, reference (and the 1.0 values: daily, note, synthesis, raw capture) | `genre` |
| lifecycle | draft, in review, approved, superseded, archived (and the 1.0 values: inbox, triaged, filed, synthesised) | `lifecycle` |
| provenance | person, team, AI agent, import (and the 1.0 values: reviewed, unreviewed) | `provenance` |
| sensitivity | public, internal, confidential, restricted | `sensitivity` |
| review mark | still true, changed, could not re-check | `mark` (review runs) |
| entity | from the lexicon: people, organisations, places, projects, topics | `entity` |

Each value is a SKOS concept with a preferred label, a notation (the value as written in front matter), a
definition, and alternative labels and a scope note where they are common. Identifiers never change. A new
spelling is an alternative label, never a new concept. `ontology.example.json` version 1.1 holds the starter set.
It keeps every 1.0 key and value, so an existing vault still validates.

The glossary columns are `id, pref_label, alt_labels, definition, scope_note, broader, related, exact_match,
close_match, lang`. A YAML form with a `terms:` mapping is also accepted. The compiler refuses a duplicate id, a
missing definition, a `broader` cycle, an alternative label that is another term's preferred label, and a mapping
link that is not a full IRI.

### Stage 2: metadata schema

Dublin Core Terms, PROV-O and ADMS carry the meaning of each key (`mapping.ttl`). The SHACL shapes (`shapes.ttl`)
state the counts, the kinds and the allowed concepts. `validate.py` is a hand-written twin of the shapes, so no
package is needed. A test requires that the two agree on every rule. Each rule has a stable id, which is also the
`sh:name` of its property shape.

Validation is non-blocking by default. Section 5 says how blocking starts.

### Stage 3: taxonomy

Hierarchy only where the meaning is "is a kind of". A term from another facet is linked by a mapping property,
never by `broader`. A term without `broader` is a top concept of its facet.

### Stage 4: thesaurus

Alternative labels, scope notes, `related` links, and `exactMatch` or `closeMatch` to outside vocabularies. A value
in front matter resolves through its notation, its preferred label or any alternative label, without regard to
case, spaces or hyphens.

### Stage 5: ontology

The OWL core reuses PROV-O, Dublin Core Terms, SKOS, ADMS and the W3C Organization Ontology. It adds only:

| Class | Sub-class of | Why it exists |
|---|---|---|
| Document | prov:Entity | the organisation's own kept documents, apart from outside sources |
| Contribution | Document | one accountable author, and no change after it is added |
| Review (alt. labels: council, arena) | prov:Activity | a question, named participants, a mode and a human close |
| Finding | prov:Entity | the review rules are about single claims |
| Source | prov:Entity | the evidence side of a check |
| Check | prov:Activity | the mark belongs to the act of checking at a time |
| Decision | Document | who decided what, and when |
| Publication | Document | released documents carry their own duties |

| Property | Domain, range | Reuses |
|---|---|---|
| checkOf | Check, Finding | sub-property of prov:used |
| checkedAgainst | Check, Source | sub-property of prov:used |
| checkStatus | Check, skos:Concept | |
| supersedes | Document, Document | sub-property of dct:replaces |
| decidedBy | Decision, prov:Agent | sub-property of prov:wasAttributedTo |
| partOfReview | any, Review | sub-property of dct:isPartOf |
| authorKind | Document, skos:Concept | |
| wasDerivedFrom, wasAttributedTo | | PROV-O, reused as they are |
| memberOf | | W3C ORG, reused as it is |

People are `prov:Person`, AI agents and import tools are `prov:SoftwareAgent`, teams are
`org:OrganizationalUnit` and the organisation is `org:Organization`. The core declares one bridge axiom:
`org:Organization` is a sub-class of `prov:Organization`, so a team can be the agent of a document. The core has no
equivalence to any other system. A new class needs a question that the vocabulary cannot answer.

### Stage 6: knowledge graph

`kg.py` turns the validated records and the review runs into one Turtle file. Every edge has a predicate from
stages 1 to 5. A test holds the graph to that list. Indexes, layouts and dashboards are views over this file. A
build is labelled (`--build-id`), its counts and input hashes are in `BUILD.json`, and a link that resolves to no
record is counted, never invented. The builder also reports each document that another document supersedes but
whose lifecycle does not say `superseded`.

## 5. Validation, backtest and progressive blocking

A rule that blocks on day one blocks every old note. So blocking starts in three steps.

1. **Backtest.** `backtest.py` runs every rule over every existing record, read-only. For each rule it gives
   records checked, passed and failed, the failures by author, folder and month, and the top failure signatures
   (rule, field, value class). It never shows a value. Each rule gets one verdict:

   | Verdict | Rule |
   |---|---|
   | CLEAN | no failures |
   | NOISY | every failure is "legacy", or current failures are at most 5 % of all failures |
   | REAL | anything else |

   A failure is legacy when its record is dated before the cutoff month. The cutoff is `validation.schema_since`
   when set, else the first month in which a record passes the rule. A record's date is `created`, else a date in
   its path. A failure with no date counts as current.

2. **Progressive blocking.** `validation.blocking` is `none` (the default), `all`, or a list of rule ids. Put the
   CLEAN rules in the list at once. `validate` and `kg` exit 1 only when a listed rule fails.

3. **Shadow.** `shadow record --day D` appends one row for each rule to `shadow/ledger.csv`: the records dated D
   that were checked, and the violations. `shadow ready` calls a rule READY after N clean days in a row (N =
   `validation.ready_days`, default 3). A clean day has at least one record checked and no violation. It prints
   the READY list and the exact `blocking:` line to paste.

## 6. Adapters

Each adapter is optional and read-only against its source. The mapping table of each one is in
[README.md](README.md#adapters).

| Adapter | Source | Notes |
|---|---|---|
| markdown | a folder of Markdown with YAML front matter | the universal default; reuses `_vault.py` and `graph.py` |
| obsidian | an Obsidian vault | front matter, tags (`#facet/value`), aliases, `[[wikilinks]]` as typed links, inline `key:: value` fields |
| csv_register | one CSV register | column mapping, list cells, one kind for every row if wanted |
| export_json | a folder of JSON exports | a small mapping file: dotted paths, defaults, value translation, links |
| rdf_export | another system's RDF review records | a mapping file of classes, properties and marks; optional contribution folder |

A new adapter is one module with `read(path, options, config)` that returns Records (and optionally
`read_reviews`). It never writes to its source.

## 7. Reviews and the change query

A review lives in `reviews/<id>/`: `review.md` (title, convener, question, mode) and one CSV file for each run. Each
row re-checks one finding: `finding, statement, stated_in, source, mark, checked_on, checked_by`. The finding id is
the same in every run. `changes.py` compares two runs of one review and lists each finding as changed, unchanged,
added or dropped. It keys on the finding id, never on text or time.

## 8. Operations on a small machine

- **Hardware.** One small server, a single-board computer or a laptop. A build of a few thousand notes takes
  seconds and a few tens of megabytes of memory.
- **Load.** Run the timers under `nice -n 19`. Run the backtest when the machine is quiet. Nothing runs all the
  time.
- **Backups.** The record is plain files. Back up the notes, `org.yaml`, the glossary, `reviews/`, `build/` and
  `shadow/`. `kg/` can always be rebuilt.
- **Optional triplestore.** Load `vocab.ttl`, `core.ttl` and `kg/graph.ttl` into a self-hosted store (Apache Jena
  Fuseki or Oxigraph) only when one of these is true: you need SPARQL for questions that `changes.py` and simple
  scripts cannot answer; the graph is larger than about one million triples; several tools must query the same
  graph at the same time. The store must load the same files and be rebuildable from them. It is never the record.
- **Optional checks.** With rdflib and pyshacl installed, you can run `pyshacl -s build/<v>/shapes.ttl
  kg/graph.ttl`. The stdlib validator already enforces the same rules.

## 9. Governance

The vocabulary, the schema and the ontology are code: versioned, reviewed and compared. It is never "set and
forget".

| Item | Cadence (default, in `org.yaml` `review:`) | Output |
|---|---|---|
| vocabulary and glossary | every 90 days | a decision record; a new `version`; `init` |
| shapes and blocking list | every 90 days, and after each shadow READY | a decision record; a new `blocking:` line |
| ontology core | every 180 days | a decision record |
| notes not re-checked | 365 days (`stale_note_days`) | a list for the owners |

An overdue review is itself a finding. Changes are additive: a removed concept or a changed preferred label needs a
new minor version and a note in the decision record.

### Roles

| Role | May | Does |
|---|---|---|
| owner | approve documents, publish, change `org.yaml`, decide deletion | accountable for one area (a policy set, a register) |
| curator | change the glossary, the facets, the shapes, the blocking list; run init and the reviews | keeps the vocabulary current; reads the shadow report each week |
| contributor (a person or an AI agent) | add documents and contributions, create-only | writes front matter; an AI agent's output stays a draft |
| reader | read what the sensitivity allows | reports a wrong or missing term to the curator |

A member never approves a request that the same member made.

### Retention and deletion

- `retention.draft_days`: drafts with no change for this many days are proposed for archive.
- `retention.archived_days`: 0 keeps archived documents. A positive number proposes deletion to the owner that many
  days after archive. Only the owner deletes, and the deletion is a decision record.
- A superseded document is kept for the record. Its lifecycle says `superseded`.
- Contributions are never deleted by a tool. A correction is a new document that supersedes the old one.

## 10. Privacy and self-hosting

- No third-party service: no hosted model, no hosted search, no analytics, no telemetry. The tools open no
  network connection.
- No secret goes in a file, a log line or a record. A member identifier is not an email address.
- The backtest and the validator report value classes, never values.
- `sensitivity: restricted` content does not go to an AI agent or an outside service unless the owner approves.
- Example and test data use synthetic values only (example.org, example.net, member-a01).
- A public copy of any part goes through the organisation's own scrub first. The knowledge graph and the reports
  stay private.

## 11. Worked example: Example Organisation, from empty to first query

The fictional Example Organisation (`https://example.org/`) is in `example/`. The steps, with what each produces:

1. `org.yaml`: namespace `https://example.org/ns/kb/`, prefix `ex`, language `en-GB`, all seven facets.
2. `glossary.csv`: six terms. `supplier` is a kind of `procurement`, which is a kind of `operations`.
   `procurement` has a close match to an outside vocabulary.
3. `init` writes `build/0.1.0/`: 6 domain, 11 genre, 9 lifecycle, 6 provenance, 4 sensitivity, 3 review-mark and
   8 entity concepts.
4. Sources: six Markdown notes (two from 2025, before the schema) and a decision register with two rows.
5. `validate`: 15 records (8 documents, 1 review, 6 checks). Three have issues: the two 2025 notes (no title, no
   created date, no genre) and one brief with the domain term `catering`, which is not in the glossary (a Warning).
6. `backtest`: `doc-title`, `doc-created` and `doc-genre` are NOISY (only 2025 notes fail, and the cutoff is
   2026-09). `doc-domain` is REAL (a December 2026 note fails). `doc-lifecycle`, `check-mark` and the other rules
   are CLEAN.
7. `blocking: [doc-lifecycle, check-mark, ...]` for the CLEAN rules. When the new notes of three days in a row pass
   `doc-title`, `doc-created` and `doc-genre`, `shadow ready` lists them as READY and prints the longer `blocking:` line.
8. `kg` builds the graph: two decisions from the register, a superseded travel policy, a meeting note by a member
   of the operations team, and one review with two runs.
9. `changes --review quarterly-check --from 2026-q3 --to 2026-q4`: F-02 changed (still true to changed), F-01
   unchanged, F-04 added (could not re-check), F-03 dropped. The copied F-01 row in 2026-q4 counts once.

## 12. Files

| Path | Stage |
|---|---|
| `org.yaml` (example), `config.py` | configuration |
| `vocab.py`, `glossary.template.csv`, `../ontology.example.json`, `../lexicon.example.json` | 1, 3, 4 |
| `templates/mapping.ttl.tmpl`, `templates/shapes.ttl.tmpl`, `validate.py`, `backtest.py`, `shadow.py` | 2 |
| `templates/core.ttl.tmpl` | 5 |
| `kg.py`, `changes.py`, `reviews.py` | 6 |
| `adapters/` | sources |
| `init.py` | writes the organisation's build |
| `turtle_lite.py`, `yaml_lite.py` | readers and writers |
| `tests/test_ontology_pipeline.py` (repository root) | every stage, on synthetic data |

## Appendix A. Case study: an operations platform with its own second brain

<!-- appendix-a -->
One larger operations platform already runs its own second brain. It shows how an existing system plugs in as one
source among others.

| Platform part | Here |
|---|---|
| its governed scheme (facets, platform terms, acronyms, check status) | stays its own; terms that matter to the organisation go in the glossary, with `exact_match` to the platform's IRIs |
| its front-matter schema and shapes | the same standards (Dublin Core Terms, PROV-O); its keys map through the adapter aliases |
| its council records (councils, contributions, findings, checks) as Turtle | the `rdf_export` adapter, with a mapping file for its classes, properties and marks |
| its marks "still true", "changed", "partly changed", "could not re-check" | `still-true`, `changed`, `changed` ("partly changed" is an alternative label of changed), `could-not-recheck` |
| its contribution folder (`<task>/<account>/<stamp>-<slug>.md`) | the `contributions` block of the same mapping file |
| its live operations | out of scope: they stay on the platform |

The platform keeps its own namespace. This second brain never claims equivalence with it. It records
`skos:exactMatch` links in the glossary where a term is the same.

## Appendix B. Source

Jessica Talisman, "Ontology", Intentional Arrangement (Substack): https://jessicatalisman.substack.com/p/ontology-6a6
The six stages, the ontological commitment, reuse of standards, and "label, comment and justification" for each
custom element follow that article. This specification and the code are independent work under the repository's
licence.
