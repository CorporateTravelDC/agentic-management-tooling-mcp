---
name: second-brain-reconcile
description: Run the second brain's reconcile pass and report what is overdue, due today, due this week, new in the inbox, and missing provenance. Use for "what's due", "run the reconcile", "roll up my notes", or a scheduled evening review.
---

# second-brain-reconcile

Run one reconcile pass over the vault and report the result. The pass is
deterministic: it reads notes and writes exactly one new dated roll-up note.

## Steps

1. Optionally refresh entity links first (dry run, then apply only if the
   user agrees or this is the scheduled run they set up):

   ```sh
   python -m second_brain.link_pass --vault "$VAULT" --lexicon "$LEXICON"
   python -m second_brain.link_pass --vault "$VAULT" --lexicon "$LEXICON" --apply
   ```

2. Run the reconcile:

   ```sh
   python -m second_brain.reconcile --vault "$VAULT"
   ```

   Add `--summarize-cmd "<command>"` only if the user has set up a summary
   command (a local or hosted model runner that reads stdin).
3. If it prints `skipped: nothing changed since the last run`, say so in one
   line. That is the SR-2 gate working, not an error. Use `--force` only when
   the user asks for a fresh roll-up anyway.
4. Otherwise read the roll-up note it printed and give the user a short
   summary: overdue first, then today, then this week, then new inbox notes
   and notes missing provenance.

## Rules

* Do not edit the roll-up or any other note. If something needs fixing, file a
  new note with the second-brain-remember skill.
* The model summary section is marked unreviewed. Say so when you quote it.
* Every run is logged (SR-1) in `$SECOND_BRAIN_STATE/runs.csv`; do not delete it.
