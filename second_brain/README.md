# second_brain: a governed second brain in plain files

Small, working reference code for a "second brain": a notebook of plain
Markdown files that you and your AI agents share. It is the companion code for
the explainer in [EXPLAINER.md](EXPLAINER.md), and it is meant to be tried
alongside any second-brain tutorial, not instead of one.

Everything here is Python standard library only (3.11 or newer), works on any
folder of Markdown files, and does not care which model or agent you use.

What you get:

| File | What it does |
|---|---|
| `run_rules.py` | SR-1 (every run leaves a log line) and SR-2 (no new input, no model call) |
| `remember.py` | Writes new, attributed notes into the inbox. Create-only, with a hash ledger. |
| `ontology.example.json` | The seven facets every note can be described by |
| `lexicon.example.json` | A short list of entities (people, orgs, places, projects, topics) |
| `graph.py` | Builds a graph of the vault. Read-only. Outputs JSON and a standalone HTML page. |
| `link_pass.py` | Creates entity hub notes and keeps a marked footer of links on notes that mention them |
| `reconcile.py` | The nightly pass: what is overdue, due today, due this week, new, or missing provenance |
| `schedule/` | Example systemd user timer (and a cron line below) |
| `nextcloud/` | Example container setup so the notebook lives in its own, movable home |
| `skills/` | Two agent skills that call the modules above |
| `ontology_pipeline/` | Optional, for an organisation: the six stages of the Ontology Pipeline (vocabulary, schema, taxonomy, thesaurus, ontology, knowledge graph) over the same vault, with a backtest before any rule blocks. See [ontology_pipeline/README.md](ontology_pipeline/README.md) |

## The principle: the vault is the record

Turn off your model's built-in memory feature, in whichever assistant or agent
you use, and point it at the vault instead. Built-in memory is convenient, but
it condenses, merges and overwrites its own notes about you, and you can't see
the history.

Your agent's local memory (a short memory file, its transcripts) is a sticky
note on the monitor. It's handy for "where was I". The vault is the record:
anything worth keeping gets filed there, with a date, an author and a place in
the graph.

Two habits keep the record trustworthy:

* **Agents write create-only.** They add new notes and never edit or delete.
  A correction is a new note that points at the old one. Only a person edits
  or deletes.
* **Every note says who wrote it.** `author`, `author_kind` (human or agent)
  and `provenance` in the front matter.

## Vault layout

PARA-style folders, all plain Markdown:

```
vault/
  00-Inbox/        anything new: quick notes, agent notes, recorder exports
  01-Sources/      daily notes, manuals, imports
  02-Concepts/     ideas and methods in your own words
  03-Entities/     one hub note per person, org, place, project or topic
  04-Syntheses/    roll-ups; the reconcile writes 04-Syntheses/daily/
  05-Skills/       your own how-tos and agent skills you want to keep
  06-AI-Memory/    what agents keep for the record, plus ledger.jsonl
  99-Archive/      finished or retired notes
```

A note looks like this. Only the front matter fields you want are needed:

```markdown
---
author_kind: human
author: "Placeholder Person One"
domain: projects
genre: note
provenance: human
---
# Kickoff thoughts

Talked with Sample Studio about [[Example Project Alpha]].

- [ ] send the outline due: 2027-01-15

## Provenance

- [[2027-01-04]]
```

## Using it with Obsidian and Nextcloud

1. Run Nextcloud in a container (see [nextcloud/README.md](nextcloud/README.md))
   and create a `vault` folder with the folders above.
2. Sync that folder to your computer with the Nextcloud desktop client.
3. In Obsidian, "Open folder as vault" and pick the synced folder. Wikilinks,
   backlinks and the graph view work out of the box.
4. Point the scripts here at the same folder: `--vault ~/Nextcloud/vault`.

Obsidian edits the files, Nextcloud keeps and syncs them, and nothing locks the
notes into one app.

All examples below run from the repository root:

```sh
export VAULT=~/Nextcloud/vault
export SECOND_BRAIN_STATE=~/.local/state/second-brain   # the default
```

## run_rules.py: SR-1 and SR-2

Two rules for every automated run.

* **SR-1, every run leaves a record.** `log_usage(skill, model, status,
  gate_result, input_tokens=0, output_tokens=0)` appends one row to
  `$SECOND_BRAIN_STATE/runs.csv`. It never raises, so put it in a `finally`
  block and a crash still gets logged.
* **SR-2, no new input, no model call.** `check_gate(skill, content)` returns
  `True` when the content changed (or on the first run). `commit_gate(skill,
  content)` stores the new hash, and you call it only after the work
  succeeded, so a crash halfway leaves the gate open and the next run retries.
  `check_gate(..., force=True)` always returns `True`.

```python
from second_brain import run_rules

status, gate = "error", "new"
try:
    if not run_rules.check_gate("weekly-review", inputs):
        status = gate = "skipped"
    else:
        write_review(inputs)
        run_rules.commit_gate("weekly-review", inputs)
        status = "ok"
finally:
    run_rules.log_usage("weekly-review", "deterministic", status, gate)
```

Hash only content: never timestamps or run ids, or the gate never closes.

(The `agentic/` tools elsewhere in this repository use "SR1" and "SR2" for
their own mutation and model-routing rails. Here, SR-1 is the run log and SR-2
is the hash gate.)

## remember.py: create-only, attributed notes

```sh
python -m second_brain.remember --vault "$VAULT" --author sample-agent --kind agent \
  --domain home --title "Gutter cleaning" "- [ ] confirm the gutter cleaning time due: 2027-02-03"
```

This writes `00-Inbox/<UTC stamp>-<slug>.md` with front matter (`author`,
`author_kind`, `source`, `lifecycle: inbox`, `provenance`, optional `domain`
and `genre`). The file is opened with `O_EXCL`, so it can never overwrite an
existing note; a name clash gets `-2`, `-3` and so on. Each write appends
`{path, sha256, author, at}` to `06-AI-Memory/ledger.jsonl`, so any copy of the
vault (a laptop, a phone, a restored backup) can be checked against the record.

Use `-` as the text to read from stdin, and `--kind human` for your own notes.
Note that the ledger hash is of the note as first written. If you later run the
link pass, the only difference you should see is the marked footer.

## ontology.example.json: seven facets

Every note can be described along the same seven lines:

* **domain**: what it's about (writing, health, finance, projects, learning, home)
* **genre**: what kind of note (daily, note, synthesis, meeting, raw-capture)
* **lifecycle**: where it sits in triage (inbox, triaged, filed, synthesised, archived)
* **provenance**: who wrote it and whether a person reviewed it (human, agent, imported, reviewed, unreviewed)
* **entity**: the named things it covers, from the lexicon
* **derivation**: which earlier note a claim came from, stated by the author in a `## Provenance` section
* **linkage**: connections the tools work out themselves (links, mentions, co-mentions, daily order)

Copy the file and change the values to fit your life. Start with three in
front matter (domain, genre, provenance) and add the rest when you want them.

## lexicon.example.json: the entity list

A short, curated list of the people, organisations, places, projects and topics
the vault tracks, each with a subtype and optional aliases. The examples are
all synthetic ("Example Project Alpha", "Sample Studio", "Placeholder Person
One"); replace them with your own. Add a name only once it keeps coming up.

## graph.py: a read-only graph

```sh
python -m second_brain.graph --vault "$VAULT" --lexicon second_brain/lexicon.example.json --out ~/vault-graph
```

Reads the vault, never writes it, and refuses an output folder inside the
vault. Writes `graph.json` and `graph.html` (a standalone page with an inline
force layout; no external scripts). Open the HTML in any browser.

Nodes are notes, entities and facet values. Edges are `[[wikilinks]]`
(`links_to`), front matter facets, derivation edges from a `## Provenance`
section (`derived_from`, or `corrects:` / `summarises:` prefixes), `mentions`
where an entity name or alias appears, and the computed linkage edges
`co_mentioned` and `precedes`.

## link_pass.py: entity hubs and a marked footer

```sh
python -m second_brain.link_pass --vault "$VAULT" --lexicon second_brain/lexicon.example.json          # dry run
python -m second_brain.link_pass --vault "$VAULT" --lexicon second_brain/lexicon.example.json --apply  # write
```

Creates `03-Entities/<Entity>.md` for each entity that has no hub yet (an
existing hub is never changed) and keeps one marked footer on every note that
mentions an entity:

```
<!-- auto-wikilinks -->
Mentioned: [[Example Project Alpha]] · [[Sample Studio]]
<!-- /auto-wikilinks -->
```

Only the text between the markers is ever touched. Running it twice changes
nothing the second time. It skips `03-Entities/`, `06-AI-Memory/` and
`99-Archive/`.

## reconcile.py: the nightly pass

```sh
python -m second_brain.reconcile --vault "$VAULT"
python -m second_brain.reconcile --vault "$VAULT" --summarize-cmd "my-model-cli --prompt-file summary.txt"
```

Deterministic by default. Each run:

* finds notes that are new or changed since the last run (by hash),
* collects open tasks with a date from every note, in either style:
  `- [ ] water the plants due: 2027-03-07` or the Obsidian Tasks style
  `- [ ] water the plants 📅 2027-03-07`,
* lists overdue, due today, due in the next 7 days, new inbox notes, and
  changed notes with no `provenance`,
* writes ONE new note, `04-Syntheses/daily/<YYYY-MM-DD>-reconcile.md`
  (create-only; a second run the same day gets `-2`), with a `## Provenance`
  section naming the notes it summarised.

SR-2 skips the run when nothing changed since the last successful run that
day; SR-1 logs every run, skipped or not. `--summarize-cmd` pipes the roll-up
to any command on stdin, local or hosted, and appends its output under a
"Model summary (unreviewed)" heading. If the command fails, the plain roll-up
is still written and the run is logged as `fallback`. `--force` runs even when
nothing changed.

## Scheduling

systemd user timer (examples in `schedule/`, 21:30 every evening):

```sh
cp second_brain/schedule/second-brain-reconcile.* ~/.config/systemd/user/
# edit the two paths in the .service file
systemctl --user daemon-reload
systemctl --user enable --now second-brain-reconcile.timer
```

Or one cron line (`crontab -e`), also 21:30 every evening:

```
30 21 * * * cd "$HOME/src/agentic-management-tooling-mcp" && nice -n 19 python3 -m second_brain.reconcile --vault "$HOME/Nextcloud/vault" >> "$HOME/.local/state/second-brain/cron.log" 2>&1
```

## ontology_pipeline/: the same vault, governed for an organisation

When more than one person (or agent) writes to the vault, the terms drift and old
notes go stale. `ontology_pipeline/` adds the six stages of the Ontology Pipeline
(Jessica Talisman, "Ontology", Intentional Arrangement): one `org.yaml` gives the
organisation its own namespace; `init` writes a SKOS vocabulary (from
`ontology.example.json`, a glossary and the lexicon), SHACL shapes and an OWL core;
`validate`, `backtest` and `shadow` start blocking rule by rule; `kg` builds a typed
knowledge graph; `changes` answers "what changed between two reviews". Adapters read
Markdown, Obsidian, CSV registers, JSON exports and RDF exports, read-only.

Start with [ontology_pipeline/QUICKSTART.md](ontology_pipeline/QUICKSTART.md); the
design is in [ontology_pipeline/SPEC.md](ontology_pipeline/SPEC.md). Same rules as
here: standard library only, plain files, create-only writes, synthetic tests.

`ontology.example.json` is now version 1.1: it adds values for organisations, two
facets (`sensitivity`, `review-mark`) and an optional `thesaurus` block per facet.
Every 1.0 key and value is unchanged.

## atlas/: what a reader gains from a publication

A recommendation list tells a reader who else reads a publication. It does not tell
the reader what the publication thinks about. `atlas/` shows that. It reads what a
publication has published, a folder of Markdown posts with front matter or an RSS or
Atom feed, and draws its concept clusters on one page.

It runs five stages, in the order of the Ontology Pipeline (Jessica Talisman,
"Ontology", Intentional Arrangement). A controlled vocabulary comes before any graph:

1. **Collect.** Read the published posts only. A post with `draft: true` is skipped.
2. **Vocabulary.** Take the author's tags. Fold the case, merge synonyms with an alias
   table and drop the format words (for example "weekly recap"). Keep a term when at
   least `min_count` posts carry it.
3. **Infer.** Give an untagged post the terms its own text uses at least `infer_min`
   times. The page shows these tags dashed, so a reader can see which tags the author
   gave and which the vocabulary gave.
4. **Relate.** Count the concept pairs that share posts, weighted by Jaccard overlap.
5. **Cluster.** Pull concepts together with weighted label propagation, over the pairs
   at or above `minj`. The order is fixed, so one archive always gives one map. Each
   cluster takes the name of its most-used concept.

The posts that no term places are listed as vocabulary gaps: tag them, or add a term.

```sh
python -m second_brain.atlas build --markdown ~/blog/_posts --config my-atlas.json --out ~/atlas-out
python -m second_brain.atlas build --feed https://blog.example.org/feed.xml --config my-atlas.json --out ~/atlas-out
python -m second_brain.atlas compare --a-markdown ~/blog/_posts --b-feed other.xml \
    --a-name "Ours" --b-name "Theirs" --config my-atlas.json --out ~/atlas-out
```

Copy [atlas/atlas.example.json](atlas/atlas.example.json) to start a config. It holds the
publication's name and links, the alias table, the drop list, the three thresholds and
`site_base` / `site_suffix` (each post's link is `site_base` + slug + suffix). A post can
list its other copies in front matter. `substack_url` is read as one of them:

```yaml
syndication:
  - site: Social
    url: https://social.example.com/post/example
  - "Newsletter | https://newsletter.example.net/p/example"
```

`compare` runs one vocabulary and one clustering over two publications. It lists the
clusters both cover, and the clusters only one of them covers.

The output is `atlas.json` and `atlas.html` (or `compare.json` and `compare.html`).
**Both are public-safe by design.** They hold only what the published posts already
show: titles, dates, tags, links and the hosts of the sources a post cites. They never
hold a file name, a folder or a vault path. The tool refuses to write output that looks
like it holds one (exit 3), and it refuses an output folder inside the source folder.
The page links only https URLs, loads no outside script and sets every value as text.

## Skills

`skills/second-brain-remember/` and `skills/second-brain-reconcile/` are agent
skills (a `SKILL.md` each) that call the modules above. See
[skills/README.md](skills/README.md).

## Tests

```sh
python -m pytest tests/test_second_brain.py tests/test_ontology_pipeline.py tests/test_atlas.py
```

All tests use small synthetic vaults in a temporary folder.

## Where this came from

This folder is a small, generic version of tooling that runs every day in a
larger platform. The platform-specific originals live in
github.com/CorporateTravelDC/ctdi-dispatch. Expect this folder to stay small:
it is the pattern, not the platform.
