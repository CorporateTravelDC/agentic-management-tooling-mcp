# Second Brain, Governed

*A companion to Opinion AI's Claude second brain tutorial: what we added on top after running the same pattern every day since June.*

Opinion AI's "Claude Second Brain" is one of the clearest walk-throughs of the idea: an "AI vampire" that feeds on useful information, learns from your corrections, and connects something you learned six months ago to what you're building today. It does that with parts you already have: memory, Skills, Cowork, agents, hooks and scheduled tasks.

If you're following the tutorial, this is a companion for the next stage, when the system runs every night on its own. We've run the same pattern every day since June for a small business back office, and each building block picked up one add-on along the way. Memory became append-only for agents, with every note signed by its author, so nothing you taught it gets quietly rewritten. Skills come from one signed catalogue and are installed read-only, so the instruction an agent follows is the one you approved. Cowork and each agent have their own account and key, so every action has a name on it and approvals stay with a person.

Hooks stop short of the irreversible steps (signing, pushing, publishing, deleting): the agent writes the command and you run it. Scheduled tasks log every run and skip the model when nothing has changed. And the notebook lives in plain files, in a container you can move, so it outlasts any one app. None of this replaces anything in the tutorial; each piece sits on top of what you'll already have built. The sections below start with the notebook and its graph, take the add-ons one at a time, and end with where to find every skill and module mentioned, in our public toolkit.

## The note space and its graph

Before the add-ons, here's the notebook itself, because the graph is where a second brain starts to feel like one.

The vault is a set of plain folders, PARA-style: an inbox for anything new, sources (daily notes, manuals, imports), concepts, entities, syntheses (daily and weekly roll-ups), skills, the AI's own memory, and an archive. Notes link to each other with ordinary `[[wikilinks]]`, so Obsidian's graph view and backlinks work out of the box.

On top of that sits a graph you can add whenever you're ready:

- **Entity hubs.** A short, curated list of the people, organisations, places, systems, projects and topics the vault tracks. A link pass adds a hub note for each one and a marked footer of links on every note that mentions it, so related notes find each other without anyone linking them by hand.
- **An ontology with seven facets.** Each note is described along the same seven lines:
  - **Domain:** what it's about.
  - **Genre:** what kind of note it is (a daily log, a synthesis, a raw feed).
  - **Lifecycle:** where it sits in triage.
  - **Provenance:** who or what wrote it, and whether a human reviewed it.
  - **Entity:** the named things it covers, from the curated list.
  - **Derivation:** which earlier note or decision a claim came from, stated by the author.
  - **Linkage:** connections the compile works out on its own, such as what came before and which concepts tend to appear together.
- **A graph builder.** It reads the vault, never writes it, and produces a graph file plus an interactive page you can open in a browser.

**Working in the graph.** You don't have to adopt all of it at once:

1. Start with wikilinks and Obsidian's own graph view.
2. Put a few facets in each note's front matter (domain, genre, provenance) and ask your agent to file new notes the same way.
3. When a note builds on another, add a short `## Provenance` section naming the earlier note. That one habit turns a pile of notes into a chain you can trace.
4. Add the entity list and the link pass once the same names keep coming up.
5. Let the compile add the linkage edges, and browse the result in the graph page or in Obsidian.

Provenance is the facet that pays off most. A graph that only knows what notes are *about* can't tell you which ones to trust. One that knows who wrote each note, and what it was derived from, can.

## Why the tutorial works

- **Somewhere to keep what it learns.** No new model needed, just a durable place for methods, decisions and corrections. That's the single biggest gain.
- **Tacit knowledge as the asset.** The hundreds of small methods you've built over years are worth more once something can recall and apply them on demand.
- **Built from parts you already have.** Memory, Skills, Cowork, agents, hooks and scheduled tasks are standard features, not a custom platform.
- **Automating the collection.** A second brain that only learns when you remember to feed it stops growing. Scheduled tasks and hooks fix that.

## What to watch once it runs on its own

A second brain is useful because it holds context and can act on it. Those same two things are worth a little care once it runs unattended. None of this shows up in the first week. It shows up around day 40, at 3 a.m., when nobody is reading the logs. These are the things we ran into:

- **The notebook can be rewritten.** An older, correct decision is replaced by a newer, wrong one, and nobody can tell who changed it or when. Most of the time that isn't a person or a bug. It's the model's own memory feature quietly summarising, merging and "updating" what it thinks it knows (more on that below).
- **Every agent looks like you.** When the agents share your login, you can't tell your change from an agent doing its job, or from someone using an agent as cover.
- **Skills drift.** A skill edited in place, or an old copy still sitting in a long conversation, quietly becomes the instruction the agent follows.
- **Hooks and schedules act on their own.** Anything your terminal can do, a hook can do: commit, push, publish, delete. A schedule does it again tomorrow.
- **The notebook is tied to one app.** If the tool that holds your notes changes its terms, its format or its price, everything you've taught the system is stuck there.

## Jarvis: one notebook, many ways in

We call ours Jarvis. It's not a separate assistant; it's the notebook itself, the one place every agent reads from and writes to, and the one place I write to as well.

**Let the notebook be the memory, not the model.** Every major assistant now has a memory feature of its own, Claude included. It's convenient, but it's also where most silent rewrites come from: the model condenses, merges and overwrites its own notes about you, and you can't see the history. For the most reliable reasoning:

- **Turn off the built-in memory** in whichever model or agent you use, and point it at the notebook instead. The notebook is versioned, attributed and yours.
- **Treat the agent's local memory as a sticky note.** What it keeps between sessions (a short memory file, its transcripts) is useful for "where was I", but it's a sticky note on the monitor, not the record. Anything worth keeping gets filed in the notebook, where it gets a date, an author and a place in the graph.

**It works without the AI in the room.** That's the part that makes it useful for scheduling and day-to-day life, not just for agents:

- **As a scheduler,** a note with a date, an action and a person in it is something an agent can find, remind you about and roll into tomorrow's summary.
- **As a companion to a recorder like Plaud.** When the recorder is on the charger, or stayed home because you had a senior moment on the way out the door, the notebook still catches it. Jot the thought in Obsidian or Nextcloud Notes on your phone, or drop a photo, voice memo or file into the vault folder. It lands in the same inbox the recorder's summaries do.
- **As a replacement,** for some people, because a quick note in the right place does most of what the recorder did, and the agent summarises it the same way.

**Then a reconcile pass makes it a scheduler.** Once a night, or at times you choose, a reconcile sweeps the inbox: it files new notes, links them to the people and projects they mention, rolls up what's due, and flags anything that conflicts with what's already there. Run it with a model for the summaries, or without one for plain filing and reminders. Either way, it's your calendar and your memory working from the same notebook, whether or not an AI is involved that day.

## Building on each piece

Each building block from the tutorial stays as it is. What we added is a little structure around it.

| Building block | In the tutorial | What we added |
|---|---|---|
| Memory | A place for Claude to keep what it learns | Agents write create-only, and every note carries its author. Corrections are new notes that point to the old one. Only a human edits or deletes. |
| Skills | Reusable methods and commands | Skills come from one signed catalogue, granted per agent, installed read-only. An hourly check restores any copy that was edited and quarantines anything added. |
| Cowork and cloud agents | Connected to the same knowledge | Each agent gets its own account, connector and role. Cloud agents research and draft; they don't touch the machine the system runs on. |
| Agents | Work across projects | Every agent action is signed with that agent's own key. Approvals need a human's signature with a key no agent holds, and an idle or revoked agent switches itself off. |
| Hooks | Automate collection and use | A policy hook blocks signing, pushing, publishing and key access for every agent. The agent writes the exact command; the human runs it. |
| Scheduled tasks | Keep it learning on its own | Every recurring task goes in a registry the day it's created. Heavy jobs wait for the machine to have room, and a job whose inputs haven't changed doesn't call the model at all. |

## Two rules for every automated run

We call them SR-1 and SR-2. Every scheduled skill follows both, and together they are a little over a hundred lines of code.

- **SR-1: every run leaves a record.** One line per run: when, which skill, which model or deterministic path, and how it ended. It's written in a `finally` block, so a crash still logs. When something odd shows up in the notebook, you can see exactly which run put it there.
- **SR-2: no new input, no model call.** Before the expensive step, hash the inputs that matter and compare with the last good run. If nothing changed, stop. Store the new hash only after the work succeeds, so a crash halfway leaves the gate open and the next run retries.

Neither is complete yet. Our run log still records zero tokens for local-model runs, so it shows what ran, not what it cost. And jobs whose inputs change with the clock skip the hash gate on purpose and say so in their own code. Both rules are still the cheapest guardrails on this list.

## Keep the notebook portable

We use Obsidian, but Obsidian doesn't hold the notebook. The vault is plain Markdown files that live in Nextcloud, and Nextcloud runs as its own container. Obsidian opens that folder like any other vault, and the agents reach the same files through their own access.

That split pays off three ways:

- **The files move.** Nextcloud speaks standard protocols (WebDAV plus its own desktop and mobile sync clients), so the same notes sync to Windows, macOS, Linux, iOS and Android, or to any storage that speaks those protocols. Obsidian has a good record of not locking notes in, but a good record is a policy, and policies change. Plain files outlive any one editor.
- **The container moves.** App, database and files back up as one unit and can be stood up somewhere else if you run short of space. Kept as dated copies, those backups double as a journal of what the notebook looked like on any given day.
- **The container can serve one job on its own.** If you want the second brain for AI-assisted writing, or as your own scheduler with recordings from a voice recorder such as Plaud summarized into it, you can run just that container and keep everything else separate.

Hashes make the moving safe. Files handed into the notebook are listed with their SHA-256, snapshots are signed, and code is checked against a signed list of hashes. Any copy (a laptop, a phone, a restored container) can be checked against the record, so a file that changed in transit shows up as a mismatch instead of quietly becoming the new truth.

## Try it yourself

Everything this companion describes is in the `second_brain/` folder of our public toolkit, `github.com/CorporateTravelDC/agentic-management-tooling-mcp`, so nobody has to rebuild it from scratch. This explainer is there too, as `second_brain/EXPLAINER.md`. It's meant to be test-driven alongside the tutorial, not instead of it. It's MIT-licensed and needs nothing beyond standard Python:

- **SR-1 and SR-2,** in `run_rules.py`: the run log and the hash gate.
- **Create-only notes,** in `remember.py`: attributed notes into the inbox, never overwriting, each one recorded with its SHA-256.
- **The graph,** in `graph.py` (a read-only builder that produces a graph file and a page you open in a browser) and `link_pass.py` (entity hubs and the marked link footer), with an example ontology and entity list to start from.
- **The reconcile,** in `reconcile.py`, with example timer and cron files so you pick the time: due and overdue tasks, new inbox notes and notes missing provenance, rolled up into a new dated note each run, with an optional model summary.
- **Nextcloud,** in `nextcloud/`: an example container setup, plus notes on opening it in Obsidian and keeping dated backups as a journal.
- **Skills,** in `skills/`: `second-brain-remember` and `second-brain-reconcile` for your agent. General-purpose skills such as skill-creator come from Anthropic's public skills repository.

The same folder sits beside the rest of the toolkit's agent tools, so you can see how it fits with everything else.

## Start here

1. **Give each agent its own identity.** A separate account or connector per agent, so every action has a name on it.
2. **Make memory append-only for agents.** New notes, attributed. Corrections point back to what they correct.
3. **Keep the irreversible steps human.** Push, sign, publish, approve, delete: the agent prepares the command, and you run it.
4. **Log every run, and skip unchanged inputs.** Start with SR-1 and SR-2.
5. **Keep the notebook in plain files, in a container you can move.** Markdown in a self-hosted Nextcloud or anything that speaks open protocols, opened in whatever editor you like, with a hash beside each file.
6. **Write down each failure and the guardrail it produced.** The second brain should remember its own mistakes too.

## How ours grew

We built the platform in June; the first commit is dated 7 June 2026. The second brain followed on 20 July, with the PARA-style vault two days later. The first graph build on 18 August covered 545 curated notes. The ontology and its compile came on 18 October, and the compile has run every six hours since.

That first compile was the backfill. In one pass it read three months of notes that had been written with no ontology at all, and gave them structure: 121,615 concept assignments and 133 author-stated derivations. Nothing had to be re-tagged by hand. That's the point of keeping the notes in plain files: a better index can always be added later, over everything you've already written.

As of last night's compile (9 December, 23:45 UTC, compile number 183):

| Measure | Count |
|---|---|
| Concepts across the seven facets | 106 (59 entities, 19 domains, 9 genres, 6 linkage kinds, 5 lifecycle stages, 5 provenance kinds, 3 derivation kinds) |
| Ways those concepts are written in notes | 440 surface forms |
| Concept assignments on notes | 170,959 |
| Author-stated derivations (`## Provenance`) | 139 |
| "What came before" links | 87,645 |
| Cause-and-effect links | 1,068 |
| Cluster memberships | 55 notes, plus 4 concept clusters |
| Concept-to-concept associations | 14 |
| Agents the ontology knows by name and role | 18 |
| Tags seen / mapped to a concept so far | 662 / 119 |

And the week-by-week growth in concept assignments, from the backfill to now:

| Week of | Assignments |
|---|---|
| 18 Oct (backfill) | 121,615 |
| 26 Oct | 134,318 |
| 9 Nov | 146,746 |
| 23 Nov | 160,155 |
| 7 Dec | 170,959 |

Those figures leave out our sensitive business data. Our own graph also takes that data in, and it never leaves the box or appears here except as a count. With it included, the graph grows to more than **2.4 million** place-and-time links: 2,432,162 as of last night, connecting notes that mention the same trip, place and hour. That's the same mechanism working at operational scale. Point it at your own recurring data (a calendar, a training log, a recorder's meeting notes) and it builds the same kind of links between what you wrote and when and where it happened.

That's about 6,000 to 7,000 new assignments a week, without anyone filing anything by hand. Every new note lands already connected to the people, projects and ideas it touches, so the "you learned this six months ago" moment from the tutorial gets more likely every week instead of less.

The numbers also show what's still ahead: 543 tags haven't been mapped to a concept yet, and only 139 notes state their own provenance. Both are where the next gain comes from. Map a tag once and every note carrying it joins the graph. Add a `## Provenance` line as you write and the chain behind each idea stays traceable.

## The takeaway

Opinion AI's tutorial gets you a second brain that learns. The add-ons here are about keeping it yours as it grows: a name, a record and a limit on every part, so six months from now you still know what it learned, who taught it, and where it lives. If you build it from the tutorial, I'd love to hear what you add.

Which of these would you keep for a personal setup, and what would you add?
