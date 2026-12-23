"""Create-only, attributed note writer.

Every note lands in `00-Inbox/<UTC stamp>-<slug>.md` with front matter naming
its author. The file is opened with O_CREAT|O_EXCL, so this code can never
overwrite an existing note: on a name clash it picks the next free suffix.
Each write appends {path, sha256, author, at} to the vault's hash ledger
(`06-AI-Memory/ledger.jsonl`), so any copy of the vault can be checked later.

A correction is a new note that points at the old one (put a `## Provenance`
section with a [[wikilink]] to it). Only a human edits or deletes.

CLI:
    python -m second_brain.remember --vault DIR --author NAME --kind agent "text"
    echo "text" | python -m second_brain.remember --vault DIR --author NAME --kind human -
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from ._vault import sha256_bytes

INBOX = "00-Inbox"
LEDGER = Path("06-AI-Memory") / "ledger.jsonl"
AUTHOR_KINDS = ("human", "agent")


def slugify(text: str, max_words: int = 8) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:max_words]
    return "-".join(words)[:60].strip("-") or "note"


def _quote(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def render_note(text, author, kind, source, at, domain=None, genre=None, provenance=None, title=None) -> str:
    lines = ["---"]
    generated = False
    if not (title or "").strip():
        # Every note has a title: derived from the text (heading, first sentence), draft.<genre>.<stamp> last.
        # It is marked title_generated so it can be found and renamed. The text itself is never changed.
        from . import frontmatter
        try:
            stamp = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except (TypeError, ValueError):
            stamp = None
        derived, _ = frontmatter.derive_title(text, task=genre or "raw-capture", now=stamp)
        lines.append(f"title: {_quote(derived)}")
        lines.append("title_generated: true")
        generated = True
    else:
        lines.append(f"title: {_quote(title)}")
    lines += [
        f"created: {at}",
        f"author_kind: {kind}",
        f"author: {_quote(author)}",
        f"source: {_quote(source)}",
        "lifecycle: inbox",
        f"provenance: {provenance or kind}",
    ]
    if domain:
        lines.append(f"domain: {domain}")
    lines.append(f"genre: {genre or 'raw-capture'}")
    lines.append("---")
    body = text.rstrip("\n") + "\n"
    head = f"# {title}\n\n" if (title and not generated) else ""
    return "\n".join(lines) + "\n\n" + head + body


def _create_exclusive(path: Path, data: bytes) -> None:
    """Write a brand-new file. Raises FileExistsError rather than overwrite."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def append_ledger(vault: Path, rel_path: str, digest: str, author: str, at: str) -> None:
    ledger = Path(vault) / LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    entry = json.dumps({"path": rel_path, "sha256": digest, "author": author, "at": at}, sort_keys=True)
    fd = os.open(ledger, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(entry + "\n")


def create_note(vault, rel_dir: str, stem: str, content: str, author: str, at: str) -> Path:
    """Create `<vault>/<rel_dir>/<stem>.md` (or `<stem>-2.md`, ...) create-only, then ledger it."""
    vault = Path(vault)
    folder = vault / rel_dir
    folder.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    for n in range(1, 1000):
        path = folder / (f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
        try:
            _create_exclusive(path, data)
        except FileExistsError:
            continue
        rel = path.relative_to(vault).as_posix()
        append_ledger(vault, rel, sha256_bytes(data), author, at)
        return path
    raise FileExistsError(f"no free name for {stem} in {folder}")


def remember(vault, text, author, kind="agent", source="manual", domain=None, genre=None,
             provenance=None, title=None, now: datetime | None = None) -> Path:
    """Write one attributed note into the inbox and return its path."""
    if kind not in AUTHOR_KINDS:
        raise ValueError(f"kind must be one of {AUTHOR_KINDS}")
    if not str(author).strip():
        raise ValueError("author is required")
    if not str(text).strip():
        raise ValueError("text is empty")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    stem = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{slugify(title or text)}"
    content = render_note(text, author, kind, source, at, domain, genre, provenance, title)
    return create_note(vault, INBOX, stem, content, author, at)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m second_brain.remember", description=__doc__.splitlines()[0])
    p.add_argument("--vault", required=True, help="vault folder (the one Obsidian opens)")
    p.add_argument("--author", required=True, help="who is writing: a person's or an agent's name")
    p.add_argument("--kind", choices=AUTHOR_KINDS, default="agent")
    p.add_argument("--source", default="manual", help="where the note came from (manual, recorder, chat, ...)")
    p.add_argument("--domain")
    p.add_argument("--genre")
    p.add_argument("--provenance", help="defaults to the author kind")
    p.add_argument("--title")
    p.add_argument("text", help='note text, or "-" to read stdin')
    a = p.parse_args(argv)
    text = sys.stdin.read() if a.text == "-" else a.text
    try:
        path = remember(a.vault, text, a.author, a.kind, a.source, a.domain, a.genre, a.provenance, a.title)
    except (ValueError, OSError) as exc:
        print(f"remember: {exc}", file=sys.stderr)
        return 2
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
