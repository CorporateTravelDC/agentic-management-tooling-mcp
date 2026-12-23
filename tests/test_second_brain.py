"""tests/test_second_brain.py -- second_brain/ on small synthetic vaults (no real data)."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from second_brain import graph, link_pass, reconcile, remember, run_rules  # noqa: E402

LEXICON = Path(__file__).resolve().parents[1] / "second_brain" / "lexicon.example.json"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    d = tmp_path / "state"
    monkeypatch.setenv("SECOND_BRAIN_STATE", str(d))
    return d


def write(vault: Path, rel: str, text: str) -> Path:
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


# ---- run_rules ---------------------------------------------------------------

def test_gate_open_until_commit_then_closed(state):
    inputs = {"notes": ["a", "b"]}
    assert run_rules.check_gate("job", inputs) is True
    assert run_rules.check_gate("job", inputs) is True  # check alone never closes the gate
    run_rules.commit_gate("job", inputs)
    assert run_rules.check_gate("job", inputs) is False
    assert run_rules.check_gate("job", {"notes": ["a", "c"]}) is True
    assert run_rules.check_gate("job", inputs, force=True) is True
    assert (state / "gates" / "job.hash").read_text().strip() == run_rules.content_hash(inputs)


def test_crash_leaves_gate_open(state):
    inputs = "same content"

    def job():
        status = "error"
        try:
            assert run_rules.check_gate("crashy", inputs)
            raise RuntimeError("model down")
            run_rules.commit_gate("crashy", inputs)  # noqa: unreachable on purpose
        finally:
            run_rules.log_usage("crashy", "deterministic", status, "new")

    with pytest.raises(RuntimeError):
        job()
    assert run_rules.check_gate("crashy", inputs) is True
    rows = list(csv.DictReader(open(state / "runs.csv", encoding="utf-8")))
    assert [r["status"] for r in rows] == ["error"]
    assert rows[0]["skill"] == "crashy" and rows[0]["input_tokens"] == "0"


def test_log_usage_never_raises(tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    monkeypatch.setenv("SECOND_BRAIN_STATE", str(blocker))
    assert run_rules.log_usage("s", "m", "ok", "new") is False


def test_log_usage_header_once(state):
    run_rules.log_usage("s", "m", "ok", "new", 10, 5)
    run_rules.log_usage("s", "m", "skipped", "skipped")
    lines = (state / "runs.csv").read_text().splitlines()
    assert lines[0].split(",") == run_rules.LOG_FIELDS
    assert len(lines) == 3


# ---- remember ----------------------------------------------------------------

def test_remember_never_overwrites_and_ledgers(tmp_path):
    vault = tmp_path / "vault"
    now = datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    p1 = remember.remember(vault, "Buy seeds for the plot", "sample-agent", "agent", now=now)
    first = p1.read_bytes()
    p2 = remember.remember(vault, "Buy seeds for the plot", "sample-agent", "agent", now=now)
    assert p1 != p2 and p1.read_bytes() == first
    assert p1.name == "20270102T030405Z-buy-seeds-for-the-plot.md"
    assert p2.name == "20270102T030405Z-buy-seeds-for-the-plot-2.md"
    with pytest.raises(FileExistsError):
        remember._create_exclusive(p1, b"overwrite attempt")
    assert p1.read_bytes() == first

    entries = [json.loads(x) for x in (vault / remember.LEDGER).read_text().splitlines()]
    assert len(entries) == 2
    assert entries[0]["path"] == "00-Inbox/" + p1.name
    assert entries[0]["sha256"] == hashlib.sha256(first).hexdigest()
    assert entries[0]["author"] == "sample-agent" and entries[0]["at"] == "2027-01-02T03:04:05Z"

    text = first.decode()
    assert "author_kind: agent" in text and 'author: "sample-agent"' in text
    assert "provenance: agent" in text and "lifecycle: inbox" in text


def test_remember_rejects_bad_kind_and_cli(tmp_path, capsys):
    with pytest.raises(ValueError):
        remember.remember(tmp_path, "x", "someone", "robot")
    rc = remember.main(["--vault", str(tmp_path), "--author", "Placeholder Person One", "--kind", "human",
                        "--domain", "home", "Fix the gate latch"])
    assert rc == 0
    out = Path(capsys.readouterr().out.strip())
    assert out.parent.name == "00-Inbox" and "domain: home" in out.read_text()


# ---- graph -------------------------------------------------------------------

def synthetic_vault(root: Path) -> Path:
    v = root / "vault"
    write(v, "01-Sources/2027-01-01.md", "---\ngenre: daily\ndomain: projects\nprovenance: human\n---\n"
             "Met Placeholder Person One about Project Alpha.\n")
    write(v, "01-Sources/2027-01-02.md", "---\ngenre: daily\nprovenance: human\n---\nQuiet day. See [[2027-01-01]].\n")
    write(v, "04-Syntheses/plan.md", "---\ngenre: synthesis\nprovenance: agent\nentity: [Sample Studio]\n---\n"
             "# Plan\n\nBuilds on earlier notes.\n\n## Provenance\n\n- [[2027-01-01]]\n- corrects: 2027-01-02\n")
    return v


def edge_set(g):
    return {(e["source"], e["target"], e["kind"]) for e in g["edges"]}


def test_graph_edges(tmp_path):
    v = synthetic_vault(tmp_path)
    before = {p: p.read_bytes() for p in v.rglob("*") if p.is_file()}
    g = graph.build_graph(v, LEXICON)
    es = edge_set(g)
    assert ("note:01-Sources/2027-01-02", "note:01-Sources/2027-01-01", "links_to") in es
    assert ("note:04-Syntheses/plan", "note:01-Sources/2027-01-01", "derived_from") in es
    assert ("note:04-Syntheses/plan", "note:01-Sources/2027-01-02", "corrects") in es
    assert ("note:01-Sources/2027-01-01", "entity:Placeholder Person One", "mentions") in es
    assert ("note:01-Sources/2027-01-01", "entity:Example Project Alpha", "mentions") in es  # alias
    assert ("note:04-Syntheses/plan", "entity:Sample Studio", "entity") in es
    assert ("note:01-Sources/2027-01-01", "facet:domain:projects", "domain") in es
    assert ("entity:Example Project Alpha", "entity:Placeholder Person One", "co_mentioned") in es
    assert ("note:01-Sources/2027-01-01", "note:01-Sources/2027-01-02", "precedes") in es
    # provenance links are derivation edges, not plain links
    assert ("note:04-Syntheses/plan", "note:01-Sources/2027-01-01", "links_to") not in es

    out = tmp_path / "out"
    jp, hp = graph.write_outputs(g, v, out)
    assert json.loads(jp.read_text())["stats"]["edges"]["derived_from"] == 1
    html = hp.read_text()
    assert "<script src" not in html and "http" not in html.split("<script id=\"data\"")[0].lower()
    with pytest.raises(ValueError):
        graph.write_outputs(g, v, v / "graph-out")
    assert {p: p.read_bytes() for p in v.rglob("*") if p.is_file()} == before  # read-only


# ---- link_pass ---------------------------------------------------------------

def test_link_pass_dry_run_apply_idempotent(tmp_path):
    v = tmp_path / "vault"
    body = "---\ntitle: Visit\n---\nTalked with Person Two about Sample Topic Gardening.\nNo footer yet."
    note = write(v, "02-Concepts/visit.md", body)
    plain = write(v, "02-Concepts/plain.md", "Nothing named here.\n")

    dry = link_pass.run(v, LEXICON, apply=False)
    assert dry["notes_updated"] == ["02-Concepts/visit.md"] and len(dry["hubs_created"]) == 8
    assert note.read_text() == body and not (v / "03-Entities").exists()

    rep = link_pass.run(v, LEXICON, apply=True)
    assert rep["notes_updated"] == ["02-Concepts/visit.md"]
    text = note.read_text()
    assert text.startswith(body)  # text outside the marker is untouched
    assert text[len(body):] == ("\n\n<!-- auto-wikilinks -->\nMentioned: [[Placeholder Person Two]] · "
                                "[[Sample Topic Gardening]]\n<!-- /auto-wikilinks -->\n")
    assert plain.read_text() == "Nothing named here.\n"
    assert (v / "03-Entities" / "Sample Studio.md").exists()

    hub = v / "03-Entities" / "Sample Studio.md"
    hub.write_text("my own words\n")
    again = link_pass.run(v, LEXICON, apply=True)
    assert again["notes_updated"] == [] and again["hubs_created"] == []
    assert note.read_text() == text and hub.read_text() == "my own words\n"

    # edit outside the marker: removing the mention removes only the footer
    note.write_text(text.replace("Person Two", "someone"))
    link_pass.run(v, LEXICON, apply=True)
    assert "[[Placeholder Person Two]]" not in note.read_text()
    assert "[[Sample Topic Gardening]]" in note.read_text()
    note.write_text(note.read_text().replace("Sample Topic Gardening", "plants"))
    link_pass.run(v, LEXICON, apply=True)
    assert note.read_text() == body.replace("Person Two", "someone").replace(
        "Sample Topic Gardening", "plants") + "\n"


def test_link_pass_replaces_block_in_place(tmp_path):
    v = tmp_path / "vault"
    text = ("Intro about Example Town.\n\n<!-- auto-wikilinks -->\nMentioned: [[Old Thing]]\n"
            "<!-- /auto-wikilinks -->\n\nHand-written tail.\n")
    note = write(v, "00-Inbox/n.md", text)
    link_pass.run(v, LEXICON, apply=True)
    new = note.read_text()
    assert new.startswith("Intro about Example Town.\n\n<!-- auto-wikilinks -->\nMentioned: [[Example Town]]\n")
    assert new.endswith("<!-- /auto-wikilinks -->\n\nHand-written tail.\n")


# ---- reconcile ---------------------------------------------------------------

def task_vault(root: Path) -> Path:
    v = root / "vault"
    write(v, "01-Sources/tasks.md", "---\nprovenance: human\n---\n"
             "- [ ] pay the sample bill due: 2027-03-01\n"
             "- [ ] renew the library card 📅 2027-03-10\n"
             "- [ ] water the plot due: 2027-03-07\n"
             "- [ ] call Placeholder Person One 📅 2027-03-08\n"
             "- [x] done already due: 2027-02-01\n"
             "- [ ] someday, no date\n")
    write(v, "00-Inbox/quick.md", "A quick jot with no front matter.\n")
    return v


def test_reconcile_buckets_rollup_and_skip(tmp_path, state):
    v = task_vault(tmp_path)
    today = date(2027, 3, 3)
    p = reconcile.reconcile(v, today=today)
    assert p.relative_to(v).as_posix() == "04-Syntheses/daily/2027-03-03-reconcile.md"
    text = p.read_text()
    over = text.split("## Overdue")[1].split("## Due today")[0]
    week = text.split("## Due in the next 7 days")[1].split("## New in the inbox")[0]
    assert "pay the sample bill" in over and "water the plot" not in over
    assert "water the plot" in week and "call Placeholder Person One" in week
    assert "renew the library card" in week and "done already" not in text  # 03-10 = today + 7
    inbox = text.split("## New in the inbox")[1].split("## Missing provenance")[0]
    assert "[[00-Inbox/quick]]" in inbox
    missing = text.split("## Missing provenance")[1].split("## Provenance")[0]
    assert "[[00-Inbox/quick]]" in missing and "tasks" not in missing

    first = p.read_bytes()
    assert reconcile.reconcile(v, today=today) is None  # SR-2: nothing changed
    assert p.read_bytes() == first

    forced = reconcile.reconcile(v, today=today, force=True)
    assert forced.name == "2027-03-03-reconcile-2.md" and p.read_bytes() == first  # create-only

    write(v, "00-Inbox/second.md", "---\nprovenance: human\n---\nAnother jot.\n")
    third = reconcile.reconcile(v, today=today)
    assert third.name == "2027-03-03-reconcile-3.md"
    t3 = third.read_text()
    assert "[[00-Inbox/second]]" in t3 and "[[00-Inbox/quick]]" not in t3.split("## Provenance")[0]

    rows = list(csv.DictReader(open(state / "runs.csv", encoding="utf-8")))
    assert [(r["status"], r["gate_result"]) for r in rows] == [
        ("ok", "new"), ("skipped", "skipped"), ("ok", "forced"), ("ok", "new")]
    ledger = (v / remember.LEDGER).read_text().splitlines()
    assert len(ledger) == 3


def test_reconcile_summarize_cmd_and_fallback(tmp_path, state):
    v = task_vault(tmp_path)
    script = write(tmp_path, "fake_model.py", "import sys\nprint('SUMMARY lines=%d' % len(sys.stdin.read().splitlines()))\n")
    p = reconcile.reconcile(v, today=date(2027, 3, 3), summarize_cmd=f"{sys.executable} {script}")
    text = p.read_text()
    assert "## Model summary (unreviewed)" in text and "SUMMARY lines=" in text

    bad = write(tmp_path, "bad_model.py", "import sys\nsys.exit(3)\n")
    p2 = reconcile.reconcile(v, today=date(2027, 3, 3), force=True, summarize_cmd=f"{sys.executable} {bad}")
    assert "Skipped: the summary command failed (exit 3)" in p2.read_text()
    rows = list(csv.DictReader(open(state / "runs.csv", encoding="utf-8")))
    assert [r["status"] for r in rows] == ["ok", "fallback"]


def test_remember_without_a_title_derives_one(tmp_path):
    """Every note has a title: derived from the text, marked title_generated; the text is unchanged."""
    now = datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    p = remember.remember(tmp_path, "Buy seeds for the plot. Then water them.", "sample-agent", "agent", now=now)
    text = p.read_text(encoding="utf-8")
    assert 'title: "Buy seeds for the plot"' in text and "title_generated: true" in text
    assert text.rstrip().endswith("Buy seeds for the plot. Then water them.")
    p2 = remember.remember(tmp_path, "| only | a table |", "sample-agent", "agent", now=now)
    assert 'title: "draft.raw-capture.20270102T030405Z"' in p2.read_text(encoding="utf-8")
    p3 = remember.remember(tmp_path, "Body text.", "sample-agent", "agent", now=now, title="Given title")
    t3 = p3.read_text(encoding="utf-8")
    assert 'title: "Given title"' in t3 and "title_generated" not in t3 and "# Given title" in t3
