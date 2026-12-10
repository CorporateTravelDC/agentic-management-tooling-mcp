---
name: second-brain-remember
description: Capture a fact, decision, correction or quick note into the second-brain vault as a new, attributed, create-only note. Use when the user says "remember this", "save this to my notes", "add this to the second brain" or "note for later".
---

# second-brain-remember

File one new note in the vault inbox. Never edit or delete an existing note.

## Steps

1. Decide the text to save. Keep the user's own wording; do not summarise away
   detail they gave you. If it has a date and an action, write it as a task:
   `- [ ] <action> due: YYYY-MM-DD`.
2. If it corrects an earlier note, say so in the text and add a provenance
   section naming that note:

   ```
   ## Provenance

   - corrects: [[<earlier note name>]]
   ```

3. Run, with your own agent name as the author:

   ```sh
   python -m second_brain.remember --vault "$VAULT" --author "<your agent name>" --kind agent \
     [--domain <domain>] [--genre <genre>] [--title "<short title>"] - <<'NOTE'
   <the text>
   NOTE
   ```

   Use values from the vault's ontology for domain and genre. Leave them out
   if unsure; the nightly reconcile lists the note for triage.
4. Tell the user the path that was printed. If the command failed, report the
   error; do not retry under another author name and do not write the file
   another way.

## Rules

* Create-only. The script refuses to overwrite; never work around that.
* One author per note, and it is you. Do not write as the user.
* Do not use the model's built-in memory for this. The vault is the record;
  your local memory is a sticky note.
* Never put passwords, keys or account numbers in a note.
