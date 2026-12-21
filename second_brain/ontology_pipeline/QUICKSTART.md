# Quick start: from an empty folder to a first query

Time: about 15 minutes, plus three days of shadow before you turn on full blocking.

You need Python 3.11 or newer and this repository. You do not need any other package, any account or any
network service. Run every command from the repository root. The examples use `~/kb` for the organisation's
folder. Use your own path.

## 1. Install (1 minute)

```sh
git clone <the URL of this repository> agentic-management-tooling-mcp
cd agentic-management-tooling-mcp
python3 --version          # 3.11 or newer
```

Nothing to install. The pipeline uses the standard library only.

## 2. Make the organisation's folder (2 minutes)

```sh
mkdir -p ~/kb
cp second_brain/ontology_pipeline/example/org.yaml ~/kb/org.yaml
cp second_brain/ontology_pipeline/example/glossary.template.csv ~/kb/glossary.csv
cp second_brain/lexicon.example.json ~/kb/lexicon.json
```

Edit `~/kb/org.yaml`:

1. Set `organisation.name` and `organisation.homepage`.
2. Set `namespace.base` to an IRI under a domain that you control, ending in `/`. Set a short `namespace.prefix`.
3. Delete the `ontology:` line to use the package's `ontology.example.json`, or point it at your own copy.
4. Set `lexicon: lexicon.json`, or remove `entity` from `facets`.
5. Add three to ten of your own terms to `glossary.csv` (columns in `example/org.yaml` comments and SPEC.md).

## 3. Write the vocabulary, schema and ontology (1 minute)

```sh
python -m second_brain.ontology_pipeline.init --config ~/kb/org.yaml
```

This writes `~/kb/build/0.1.0/` with `vocab.ttl`, `mapping.ttl`, `shapes.ttl`, `core.ttl` and `INIT.json`. It is
create-only. If you change an input later, change `version` in `org.yaml` and run it again.

## 4. Pick an adapter (2 minutes)

Under `adapters:` in `org.yaml`, set `enabled: true` on the source that you have, and set its `path`:

| You have | Adapter |
|---|---|
| a folder of Markdown notes | `markdown` |
| an Obsidian vault | `obsidian` |
| a spreadsheet register (save it as CSV) | `csv_register` |
| JSON exports from another tool | `export_json` (write a `mapping.json`, see `example/exports/`) |
| another system's RDF review records | `rdf_export` (write a `mapping.json`, see `example/rdf-export/`) |

Every adapter only reads its source.

## 5. Validate (1 minute)

```sh
python -m second_brain.ontology_pipeline.validate --config ~/kb/org.yaml
```

It lists each rule and how many records break it. With `blocking: none` (the default) it never fails. It only
reports.

## 6. Backtest (2 minutes)

```sh
python -m second_brain.ontology_pipeline.backtest --config ~/kb/org.yaml --out ~/kb-reports/backtest
```

The report folder must be outside your notes. Open `~/kb-reports/backtest/backtest.md`.

## 7. Read the verdicts (2 minutes)

| Verdict | Meaning | Do this |
|---|---|---|
| CLEAN | No record breaks the rule. | Block it now (step 8). |
| NOISY | Only old notes, written before the format existed, break it. | Shadow it (step 9). Do not edit old notes to pass. |
| REAL | Notes that should follow the rule still break it. | Fix the writers (a template, an agent prompt, a habit). Then shadow it. |

The report never shows a field value. It shows the rule, the field and the class of problem (missing, not a date,
unknown concept and so on), grouped by author, folder and month.

## 8. Turn on blocking for the CLEAN rules (1 minute)

Copy the line at the end of `backtest.md` into `org.yaml`:

```yaml
validation:
  blocking: [doc-lifecycle, check-mark]
```

Now `validate` and `kg` stop (exit 1) when a record breaks one of those rules. The other rules still only report.

## 9. Shadow for three days (1 minute today, then automatic)

Record each day's counts. Give the day explicitly (UTC):

```sh
python -m second_brain.ontology_pipeline.shadow record --config ~/kb/org.yaml --day "$(date -u +%F)"
```

Add it to a timer or cron (one line, every evening; the `second_brain/schedule/` files show the pattern):

```
45 21 * * * cd "$HOME/src/agentic-management-tooling-mcp" && nice -n 19 python3 -m second_brain.ontology_pipeline.shadow record --config "$HOME/kb/org.yaml" --day "$(date -u +\%F)"
```

After three days:

```sh
python -m second_brain.ontology_pipeline.shadow ready --config ~/kb/org.yaml
```

It prints the READY rules and the exact `blocking:` line. Paste that line into `org.yaml`.

## 10. Build the knowledge graph (1 minute)

```sh
python -m second_brain.ontology_pipeline.kg --config ~/kb/org.yaml --build-id "$(date -u +%Y%m%dT%H%MZ)"
```

This writes `~/kb/kg/graph.ttl` and `BUILD.json`. Every edge has a type. Load the file into a triplestore only if
you need SPARQL (SPEC.md, section 8).

## 11. Ask what changed between two reviews (2 minutes)

Make one review with two runs:

```
~/kb/reviews/supplier-facts/review.md            front matter: title, convened_by, question
~/kb/reviews/supplier-facts/runs/2027-q1.csv     finding,statement,stated_in,source,mark,checked_on,checked_by
~/kb/reviews/supplier-facts/runs/2027-q2.csv
```

Build the graph again (step 10), then:

```sh
python -m second_brain.ontology_pipeline.changes --graph ~/kb/kg/graph.ttl \
  --review supplier-facts --from 2027-q1 --to 2027-q2
```

The answer lists each finding as changed, unchanged, added or dropped.

## Day to day

- Write notes as before. Add `genre`, `lifecycle` and `created` to the front matter. `remember.py` already writes
  `created`, `author` and `lifecycle`.
- Let the shadow timer run. Read `shadow ready` once a week, and move READY rules into `blocking`.
- Add a term to `glossary.csv` when a word keeps coming up. A new spelling is an alternative label, never a new term.
- Each quarter, review the vocabulary, the shapes and the core (SPEC.md, section 9). Record the result as a decision
  record. Change `version` and run `init`.
- Run a review run when facts in your notes can go out of date. Ask `changes` what moved.

## Troubleshooting

| Problem | Cause | Do this |
|---|---|---|
| `init: namespace.base must ... end with '/' or '#'` | the base has no last `/` | add it |
| `init: ... exists with other content` | an input changed, and init is create-only | change `version` in `org.yaml` |
| `facet entity needs a lexicon file` | `entity` is in `facets` with no lexicon | set `lexicon:`, or remove `entity` |
| `adapter markdown: path ... not found` | the path is relative to `org.yaml` | fix the path |
| every note fails `doc-genre` | old notes have no genre | normal: the backtest calls it NOISY; shadow it |
| `doc-domain` warnings | a term is not in the glossary | add the term, or an alternative label |
| `kg: BLOCKED` | a blocking rule failed | run `validate` to see which records |
| `backtest: the output folder is inside the source` | the report would land in your notes | choose a folder outside |
| `changes: run not in the graph` | the run file name differs, or the graph is old | build the graph again; use the file name without `.csv` |
| `shadow ready` shows nothing READY | fewer than 3 days, or days with no new notes | wait; a day with nothing to check is not evidence |
