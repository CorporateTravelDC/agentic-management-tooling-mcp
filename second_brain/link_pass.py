"""Idempotent entity-hub link pass.

For every entity in the lexicon:
  * creates `03-Entities/<Entity>.md` if it does not exist yet (an existing
    hub is never modified), and
  * on every note that mentions the entity by name or alias, maintains ONE
    marked footer:

        <!-- auto-wikilinks -->
        Mentioned: [[Entity A]] · [[Entity B]]
        <!-- /auto-wikilinks -->

Only the text between those markers is ever touched. Everything else in a
note stays byte-for-byte as it was. A second run with no changes in between
changes nothing. If a note no longer mentions any entity, its footer is
removed.

Dry run by default: it prints what it would do. Add --apply to write.

CLI:
    python -m second_brain.link_pass --vault DIR --lexicon FILE [--apply]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from ._vault import (atomic_write, iter_notes, load_lexicon, mention_pattern, note_id,
                     parse_front_matter, safe_filename)
from .remember import _create_exclusive

START = "<!-- auto-wikilinks -->"
END = "<!-- /auto-wikilinks -->"
BLOCK_RE = re.compile(r"\n*" + re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.DOTALL)
HUB_DIR = "03-Entities"
SKIP_PREFIXES = (HUB_DIR + "/", "06-AI-Memory/", "99-Archive/")


def hub_text(entity: dict) -> str:
    aliases = ", ".join(json.dumps(a) for a in entity["aliases"])
    lines = [
        "---",
        f"title: {json.dumps(entity['name'])}",
        "genre: entity-hub",
        f"entity_subtype: {entity['subtype']}",
        f"aliases: [{aliases}]",
        "provenance: agent",
        'author: "link_pass"',
        "author_kind: agent",
        "lifecycle: filed",
        "---",
        "",
        f"# {entity['name']}",
        "",
    ]
    if entity.get("description"):
        lines += [entity["description"], ""]
    lines += ["Notes that mention this entity link here from their auto-wikilinks footer.",
              "Open the backlinks pane to see them.", ""]
    return "\n".join(lines)


def footer(names: list[str]) -> str:
    links = " · ".join(f"[[{safe_filename(n)}]]" for n in names)
    return f"{START}\nMentioned: {links}\n{END}\n"


def updated_text(text: str, names: list[str]) -> str:
    """Return the note text with the marked footer set to `names` (or removed if empty)."""
    m = BLOCK_RE.search(text)
    if m:
        if not names:
            head, tail = text[:m.start()], text[m.end():]
            if tail.strip():
                return head + "\n\n" + tail
            return head + ("\n" if head and not head.endswith("\n") else "")
        lead = text[m.start():m.end()]
        newlines = len(lead) - len(lead.lstrip("\n"))
        return text[:m.start()] + "\n" * newlines + footer(names) + text[m.end():]
    if not names:
        return text
    sep = "" if text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
    return text + sep + footer(names)


def mentioned(text: str, entities: list[dict]) -> list[str]:
    _, body = parse_front_matter(text)
    body = BLOCK_RE.sub("\n", body)
    plain = re.sub(r"\[\[([^\]\|]+)(?:\|([^\]]*))?\]\]", lambda m: m.group(2) or m.group(1), body)
    return sorted(e["name"] for e in entities if mention_pattern(e).search(plain))


def run(vault, lexicon_path, apply: bool = False) -> dict:
    vault = Path(vault)
    entities = load_lexicon(lexicon_path)
    report = {"apply": apply, "hubs_created": [], "notes_updated": [], "unchanged": 0}
    for e in entities:
        hub = vault / HUB_DIR / f"{safe_filename(e['name'])}.md"
        if hub.exists():
            continue
        report["hubs_created"].append(hub.relative_to(vault).as_posix())
        if apply:
            hub.parent.mkdir(parents=True, exist_ok=True)
            try:
                _create_exclusive(hub, hub_text(e).encode("utf-8"))
            except FileExistsError:
                report["hubs_created"].pop()
    for path in iter_notes(vault):
        nid = note_id(vault, path)
        if nid.startswith(SKIP_PREFIXES):
            continue
        text = path.read_text(encoding="utf-8")
        new = updated_text(text, mentioned(text, entities))
        if new == text:
            report["unchanged"] += 1
            continue
        report["notes_updated"].append(nid + ".md")
        if apply:
            atomic_write(path, new)
    return report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m second_brain.link_pass", description="Entity-hub link pass.")
    p.add_argument("--vault", required=True)
    p.add_argument("--lexicon", required=True)
    p.add_argument("--apply", action="store_true", help="write changes (default is a dry run)")
    a = p.parse_args(argv)
    try:
        report = run(a.vault, a.lexicon, a.apply)
    except (ValueError, OSError) as exc:
        print(f"link_pass: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    if not a.apply and (report["hubs_created"] or report["notes_updated"]):
        print("dry run: nothing written. Re-run with --apply to write.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
