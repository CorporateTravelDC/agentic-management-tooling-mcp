"""The scheduler pass: one dated roll-up note per run, deterministic by default.

Each run:
  1. hashes every note and compares with the last run (state in
     $SECOND_BRAIN_STATE), so it knows which notes are new or changed;
  2. collects open tasks with a date from every note:
         - [ ] call the plumber due: 2027-01-05
         - [ ] renew the library card 📅 2027-01-05      (Obsidian Tasks)
  3. lists overdue / due today / due in the next 7 days, new inbox notes, and
     changed notes that have no `provenance` in their front matter;
  4. writes ONE new note `04-Syntheses/daily/<YYYY-MM-DD>-reconcile.md`
     (create-only; a second run the same day gets `-2`, `-3`, ...).

SR-2: if no note changed since the last successful run on the same day, the
run is skipped and nothing is written. SR-1: every run, skipped or not, gets
one line in the run log.

Optional model step: `--summarize-cmd "CMD"` pipes the roll-up text to any
command on stdin (a local model runner, a hosted model's CLI, a script) and
appends its stdout under a clearly marked, unreviewed section. If the command
fails, the deterministic roll-up is still written and the run is logged as
`fallback`.

CLI:
    python -m second_brain.reconcile --vault DIR [--today YYYY-MM-DD] [--force]
                                     [--summarize-cmd "CMD"] [--timeout SECONDS]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import run_rules
from ._vault import iter_notes, note_id, parse_front_matter, sha256_bytes
from .remember import create_note

ROLLUP_DIR = "04-Syntheses/daily"
ROLLUP_RE = re.compile(r"^04-Syntheses/daily/\d{4}-\d{2}-\d{2}-reconcile(-\d+)?$")
SKIP_PREFIXES = ("06-AI-Memory/", "99-Archive/")
TASK_RE = re.compile(r"^\s*[-*+]\s+\[ \]\s+(?P<text>.+?)\s*$")
DUE_RE = re.compile(r"(?:\bdue:\s*|📅\s*)(\d{4}-\d{2}-\d{2})")
MAX_LIST = 50


def _vault_key(vault: Path) -> str:
    return hashlib.sha256(str(Path(vault).resolve()).encode()).hexdigest()[:12]


def _state_path(vault: Path) -> Path:
    return run_rules.state_dir() / f"reconcile-{_vault_key(vault)}.json"


def load_state(vault: Path) -> dict:
    try:
        return json.loads(_state_path(vault).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {"notes": {}}


def save_state(vault: Path, state: dict) -> None:
    path = _state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def scan(vault: Path) -> dict:
    """Return {note_id: (sha256, meta, body)} for every note the pass reads."""
    out = {}
    for path in iter_notes(vault):
        nid = note_id(vault, path)
        if nid.startswith(SKIP_PREFIXES) or ROLLUP_RE.match(nid):
            continue
        data = path.read_bytes()
        meta, body = parse_front_matter(data.decode("utf-8", errors="replace"))
        out[nid] = (sha256_bytes(data), meta, body)
    return out


def open_tasks(notes: dict) -> list[dict]:
    tasks = []
    for nid, (_, _, body) in sorted(notes.items()):
        for line in body.splitlines():
            m = TASK_RE.match(line)
            if not m:
                continue
            d = DUE_RE.search(m.group("text"))
            if not d:
                continue
            try:
                due = date.fromisoformat(d.group(1))
            except ValueError:
                continue
            tasks.append({"note": nid, "text": m.group("text"), "due": due})
    return sorted(tasks, key=lambda t: (t["due"], t["note"], t["text"]))


def buckets(tasks: list[dict], today: date) -> dict:
    week_end = today + timedelta(days=7)
    return {
        "overdue": [t for t in tasks if t["due"] < today],
        "today": [t for t in tasks if t["due"] == today],
        "week": [t for t in tasks if today < t["due"] <= week_end],
    }


def _task_line(t: dict) -> str:
    return f"- {t['due'].isoformat()}: {t['text']} (from [[{t['note']}]])"


def render_rollup(today: date, b: dict, new_inbox: list[str], changed: list[str], missing_prov: list[str]) -> str:
    def block(title, items, empty="Nothing."):
        lines = [f"## {title}", ""]
        lines += items[:MAX_LIST] if items else [empty]
        if len(items) > MAX_LIST:
            lines.append(f"- ...and {len(items) - MAX_LIST} more")
        return lines + [""]

    lines = [
        "---",
        f'title: "Reconcile {today.isoformat()}"',
        f"created: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "author_kind: agent",
        'author: "reconcile"',
        'source: "second_brain.reconcile"',
        "genre: synthesis",
        "lifecycle: synthesised",
        "provenance: agent",
        "---",
        "",
        f"# Reconcile {today.isoformat()}",
        "",
    ]
    lines += block("Overdue", [_task_line(t) for t in b["overdue"]])
    lines += block("Due today", [_task_line(t) for t in b["today"]])
    lines += block("Due in the next 7 days", [_task_line(t) for t in b["week"]])
    lines += block("New in the inbox", [f"- [[{n}]]" for n in new_inbox])
    lines += block("Missing provenance", [f"- [[{n}]]" for n in missing_prov],
                   "Every changed note says where it came from.")
    lines += block("Provenance", [f"- summarises: [[{n}]]" for n in changed], "No notes changed.")
    return "\n".join(lines)


def summarize(cmd: str, text: str, timeout: int) -> tuple[bool, str]:
    try:
        proc = subprocess.run(shlex.split(cmd), input=text, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return False, f"{exc.__class__.__name__}"
    if proc.returncode != 0 or not proc.stdout.strip():
        return False, f"exit {proc.returncode}"
    return True, proc.stdout.strip()


def reconcile(vault, today: date | None = None, force: bool = False, summarize_cmd: str | None = None,
              timeout: int = 300) -> Path | None:
    """Run one pass. Returns the roll-up path, or None when SR-2 skipped the run."""
    vault = Path(vault)
    if not vault.is_dir():
        raise ValueError(f"vault not found: {vault}")
    today = today or datetime.now().date()
    skill = f"reconcile-{_vault_key(vault)}"
    model = shlex.split(summarize_cmd)[0] if summarize_cmd else "deterministic"
    status, gate = "error", "new"
    try:
        notes = scan(vault)
        gate_input = {"today": today.isoformat(), "notes": {k: v[0] for k, v in notes.items()}}
        if force:
            gate = "forced"
        elif not run_rules.check_gate(skill, gate_input):
            status, gate = "skipped", "skipped"
            return None

        prior = load_state(vault).get("notes", {})
        changed = sorted(n for n, (h, _, _) in notes.items() if prior.get(n) != h)
        new_inbox = sorted(n for n in changed if n.startswith("00-Inbox/") and n not in prior)
        missing = sorted(n for n in changed if not notes[n][1].get("provenance"))
        text = render_rollup(today, buckets(open_tasks(notes), today), new_inbox, changed, missing)

        status = "ok"
        if summarize_cmd:
            ok, out = summarize(summarize_cmd, text, timeout)
            if ok:
                text += ("\n## Model summary (unreviewed)\n\n"
                         f"<!-- generated by: {model}; not reviewed by a person -->\n\n{out}\n")
            else:
                status = "fallback"
                text += f"\n## Model summary\n\nSkipped: the summary command failed ({out}).\n"

        path = create_note(vault, ROLLUP_DIR, f"{today.isoformat()}-reconcile", text, "reconcile",
                           datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        save_state(vault, {"notes": {k: v[0] for k, v in notes.items()},
                           "last_run_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        run_rules.commit_gate(skill, gate_input)
        return path
    finally:
        run_rules.log_usage("reconcile", model, status, gate)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m second_brain.reconcile", description="Nightly reconcile pass.")
    p.add_argument("--vault", required=True)
    p.add_argument("--today", help="YYYY-MM-DD (default: local date)")
    p.add_argument("--force", action="store_true", help="run even if nothing changed")
    p.add_argument("--summarize-cmd", help="command that reads the roll-up on stdin and prints a summary")
    p.add_argument("--timeout", type=int, default=300, help="seconds to wait for --summarize-cmd")
    a = p.parse_args(argv)
    try:
        today = date.fromisoformat(a.today) if a.today else None
        path = reconcile(a.vault, today, a.force, a.summarize_cmd, a.timeout)
    except (ValueError, OSError) as exc:
        print(f"reconcile: {exc}", file=sys.stderr)
        return 2
    print(path if path else "skipped: nothing changed since the last run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
