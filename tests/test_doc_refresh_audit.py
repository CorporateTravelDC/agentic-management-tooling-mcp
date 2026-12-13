"""tests/test_doc_refresh_audit.py -- the adversarial doc refresh over a synthetic
mini-repo with planted drift: docs that disagree with the live facts, a doc that
disagrees with another doc, an excluded prior-audit file, struck-through text,
fenced code, a stale dated statement and a policy line. Never imports server.py."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic import doc_refresh_audit as d  # noqa: E402

README = """# Example service

The server exposes 12 tools and listens on port 8000.
It runs every 5 minutes and stores its state in state/audit.jsonl.
Configuration is read from EXAMPLE_STATE_DIR.
~~The server exposes 3 tools.~~ **Corrected 2026-01-01:** see above.
Operators must never commit secrets.
Updated 2025-01-01: the queue has 4 workers.
```
echo "this block claims 99 tools but is code"
```
Plain prose with no subject at all.
"""

OPS = """# Operations

The server listens on port 9000.
There are 11 tools registered.
"""

AUDIT_OLD = """# AUDIT 2026-01
The server exposes 12 tools (verified).
"""

LIVE_FACTS = {
    "health": {"tool_count": 11, "port": 8000, "interval_minutes": 5, "running_commit": "abc1234"},
    "fs": {"files": ["state/audit.jsonl"], "env_vars": ["EXAMPLE_STATE_DIR"]},
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTIC_MCP_STATE_DIR", str(tmp_path / "state"))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "README.md").write_text(README)
    (docs / "OPS.md").write_text(OPS)
    (docs / "AUDIT-2026-01.md").write_text(AUDIT_OLD)
    return tmp_path


def _cfg(tmp_path, **kw):
    reads: list[str] = []

    def read_file(p):
        reads.append(p)
        return Path(p).read_text()

    def list_files(glob):
        return [str(p) for p in tmp_path.glob(glob) if d.doc_blind_allowed(str(p))]

    cfg = d.DocAuditConfig(
        read_file=read_file, list_files=list_files,
        run_command=lambda cmd: {"rc": 0, "stdout": "abc1234\n", "stderr": ""} if "rev-parse" in cmd else {"rc": 1, "stdout": "", "stderr": ""},
        fact_gatherers={name: (lambda facts=facts: facts) for name, facts in LIVE_FACTS.items()},
        ledger=str(tmp_path / "ledger" / "doc-audit.jsonl"), **kw,
    )
    cfg._reads = reads  # type: ignore[attr-defined]
    return cfg


def test_extract_skips_struck_fenced_and_plain_prose(repo):
    r = d.doc_claims_extract(README, "docs/README.md")
    texts = [c["text"] for c in r["claims"]]
    assert r["struck_lines"] == 1
    assert not any("99 tools" in t for t in texts)          # fenced code is not a claim
    assert not any("3 tools" in t for t in texts)           # struck-through is not a claim
    assert not any("Plain prose" in t for t in texts)
    first = next(c for c in r["claims"] if "12 tools" in c["text"])
    assert {"noun": "tool", "value": 12, "kind": "count"} in first["pairs"]
    assert {"noun": "port", "value": 8000, "kind": "port"} in first["pairs"]
    second = next(c for c in r["claims"] if "every 5 minutes" in c["text"])
    assert second["paths"] == ["state/audit.jsonl"]
    assert r["count"] == len(r["claims"]) and "doc_refresh_audit claims" in r["count_command"]


def test_forbidden_terms_are_reported(repo):
    cfg = d.DocAuditConfig(forbidden_terms=["old-hostname.example.invalid"])
    r = d.doc_claims_extract("Reach it at old-hostname.example.invalid today.\n", "x.md", cfg)
    assert r["forbidden_hits"][0]["term"] == "old-hostname.example.invalid"


def test_blind_allowed_defaults():
    assert d.doc_blind_allowed("docs/README.md")
    for name in ("AUDIT-2026.md", "review-notes.md", "DRIFT.md", "LIVE_STATE.json", "PENTEST.md", "FINDINGS.md", "PARITY.md", "CHANGES-2026.md"):
        assert not d.doc_blind_allowed(f"docs/{name}"), name


def test_truthset_is_blind_and_runs_preflight(repo):
    cfg = _cfg(repo)
    ts = d.doc_truthset_build(cfg)
    assert cfg._reads == []                                  # no document was read to build the truth set
    assert ts["blind"] is True and ts["preflight"]["commit"] == "abc1234"
    assert ts["preflight"]["committed_is_running"] is True
    assert ts["flat"]["tool_count"]["value"] == 11 and ts["count"] == len(ts["flat"])
    # committed-is-not-running hook
    cfg2 = _cfg(repo)
    cfg2.fact_gatherers = {"health": lambda: {"running_commit": "fff9999"}}
    assert d.doc_truthset_build(cfg2)["preflight"]["committed_is_running"] is False
    # conflicting gatherers are surfaced, not merged silently
    cfg3 = _cfg(repo)
    cfg3.fact_gatherers = {"a": lambda: {"port": 1}, "b": lambda: {"port": 2}}
    ts3 = d.doc_truthset_build(cfg3)
    assert ts3["conflicts"] and ts3["flat"]["port"]["conflict"] is True
    # a gatherer that raises is an error entry, not an exception
    cfg4 = _cfg(repo)
    cfg4.fact_gatherers = {"bad": lambda: (_ for _ in ()).throw(RuntimeError("down"))}
    assert "bad" in d.doc_truthset_build(cfg4)["errors"]


def test_verify_labels_planted_drift(repo):
    cfg = _cfg(repo)
    ts = d.doc_truthset_build(cfg)
    claims = d.doc_claims_extract(README, "docs/README.md", cfg)["claims"]
    v = d.doc_claims_verify(claims, ts, cfg, today="2026-10-16")
    by = {c["text"]: c for c in v["claims"]}
    tools_line = by["The server exposes 12 tools and listens on port 8000."]
    assert tools_line["label"] == "CORRECTED"
    assert tools_line["corrections"][0] == {"noun": "tool", "doc_value": 12, "live_value": 11, "fact": "tool_count", "source": "health"}
    assert by["It runs every 5 minutes and stores its state in state/audit.jsonl."]["label"] == "HOLDS"
    assert by["Configuration is read from EXAMPLE_STATE_DIR."]["label"] == "HOLDS"
    assert by["Operators must never commit secrets."]["label"] == "NEEDS-OPERATOR-DECISION"
    stale = by["Updated 2025-01-01: the queue has 4 workers."]
    assert stale["label"] == "NEEDS-OPERATOR-DECISION" and stale["stale"] is True
    assert v["counts"]["CORRECTED"] == 1 and sum(v["counts"].values()) == v["total"]
    # a subject nothing live covers stays UNVERIFIED
    u = d.doc_claims_verify(d.doc_claims_extract("The cache holds 7 queues.\n", "q.md")["claims"], ts, cfg)
    assert u["claims"][0]["label"] == "UNVERIFIED"


def test_rewrite_plan_is_gated_and_strikes_through(repo):
    cfg = _cfg(repo)
    writes = {}
    cfg.write_file = lambda p, t: writes.__setitem__(p, t)
    ts = d.doc_truthset_build(cfg)
    claims = d.doc_claims_extract(README, "docs/README.md", cfg)["claims"]
    v = d.doc_claims_verify(claims, ts, cfg, today="2026-10-16")
    plan = d.doc_rewrite_plan("docs/README.md", README, v, cfg, today="2026-10-16")
    assert plan["blocked"] is True and "confirmed=True" in plan["reason"] and writes == {}
    edits = {e["label"]: e["new"] for e in plan["plan"]["edits"]}
    assert edits["CORRECTED"].startswith("~~The server exposes 12 tools and listens on port 8000.~~ **Corrected 2026-10-16:**")
    assert "11 tools" in edits["CORRECTED"] and "port 8000" in edits["CORRECTED"]
    assert "<!-- NEEDS-OPERATOR-DECISION 2026-10-16" in edits["NEEDS-OPERATOR-DECISION"]
    assert "~~The server exposes 3 tools.~~" in plan["plan"]["rewritten"]   # the old strike-through is kept, not nested
    done = d.doc_rewrite_plan("docs/README.md", README, v, cfg, confirmed=True, today="2026-10-16")
    assert done["written"] is True and "docs/README.md" in writes and "**Corrected 2026-10-16:**" in writes["docs/README.md"]
    # re-extracting the rewritten doc: the struck line is no longer a claim with 12 tools
    again = d.doc_claims_extract(writes["docs/README.md"], "docs/README.md", cfg)
    assert not any(p["value"] == 12 for c in again["claims"] for p in c["pairs"])
    ledger = Path(cfg.ledger)
    assert ledger.exists() and stat.S_IMODE(ledger.stat().st_mode) == 0o600
    audit = (repo / "state" / "audit.jsonl").read_text()
    assert "DOC_REWRITE_INTERCEPT" in audit and "DOC_REWRITE_WRITTEN" in audit


def test_refute_rounds_until_two_dry(repo):
    cfg = _cfg(repo)
    ts = d.doc_truthset_build(cfg)
    claims = d.doc_claims_verify(d.doc_claims_extract(README, "docs/README.md", cfg)["claims"], ts, cfg, today="2026-10-16")["claims"]
    holds = next(c for c in claims if c["label"] == "HOLDS")
    # evidence from an excluded prior-audit file is discarded
    r1 = d.doc_refute_round(claims, [{"claim_id": holds["id"], "verdict": "REFUTED", "evidence": "says so", "evidence_source": str(repo / "docs/AUDIT-2026-01.md")}], cfg=cfg)
    assert r1["applied"] == [] and r1["ignored"][0]["why"].startswith("evidence from excluded source") and r1["dry"]
    # a real refutation with a correction turns HOLDS into CORRECTED and the round is not dry
    r2 = d.doc_refute_round(r1["claims"], [{"claim_id": holds["id"], "verdict": "REFUTED", "evidence": "timer shows 10 min", "correction": "every 10 minutes"}], r1["history"], cfg)
    assert r2["applied"] == [holds["id"]] and not r2["dry"] and r2["consecutive_dry"] == 0
    assert next(c for c in r2["claims"] if c["id"] == holds["id"])["label"] == "CORRECTED"
    r3 = d.doc_refute_round(r2["claims"], [], r2["history"], cfg)
    r4 = d.doc_refute_round(r3["claims"], [{"claim_id": "nope:1", "verdict": "REFUTED", "evidence": "x"}], r3["history"], cfg)
    assert r3["dry"] and not r3["done"] and r4["dry"] and r4["consecutive_dry"] == 2 and r4["done"]
    assert r4["round"] == 4


def test_supervisory_labels(repo):
    cfg = _cfg(repo)
    claims = [{"id": f"d.md:{i}", "path": "d.md", "line": i, "text": f"c{i}", "label": "CORRECTED"} for i in range(1, 6)]
    s = d.doc_supervisory_labels(claims, {
        "d.md:1": {"reproduced": True, "source": "live /healthz"},
        "d.md:2": {"reproduced": False},
        "d.md:3": {"resolved_since": True},
        "d.md:4": {"reproduced": True, "source": "docs/FINDINGS.md"},      # excluded source -> human review
    }, cfg)
    labels = {c["id"]: c["supervisory"] for c in s["claims"]}
    assert labels == {"d.md:1": "CONFIRMED-BY-INDEPENDENT-RECHECK", "d.md:2": "COULD-NOT-REPRODUCE",
                      "d.md:3": "RESOLVED-SINCE-REPORT", "d.md:4": "NEEDS-HUMAN-REVIEW", "d.md:5": "NEEDS-HUMAN-REVIEW"}
    assert s["counts"]["NEEDS-HUMAN-REVIEW"] == 2


def test_crossdoc_contradictions(repo):
    a = d.doc_claims_extract(README, "docs/README.md")["claims"]
    b = d.doc_claims_extract(OPS, "docs/OPS.md")["claims"]
    x = d.doc_crossdoc_contradictions({"docs/README.md": a, "docs/OPS.md": b})
    subjects = {c["subject"]: c["values"] for c in x["contradictions"]}
    assert subjects["port"] == ["8000", "9000"] and subjects["tool"] == ["11", "12"]
    assert x["count"] == 2
    assert d.doc_crossdoc_contradictions([a])["count"] == 0      # one doc cannot contradict itself here


def test_defence_sheet_never_publishes_and_ledger_is_0600(repo):
    cfg = _cfg(repo)
    ts = d.doc_truthset_build(cfg)
    v = d.doc_claims_verify(d.doc_claims_extract(README, "docs/README.md", cfg)["claims"], ts, cfg, today="2026-10-16")
    sheet = d.doc_defence_sheet(v, rounds=[{"dry": True, "done": False}, {"dry": True, "done": True}], truthset=ts, cfg=cfg)
    assert sheet["published"] is False and sheet["refutation_done"] is True
    assert sheet["counts"]["claims"]["value"] == v["total"] and sheet["counts"]["claims"]["command"] == v["count_command"]
    assert sheet["preflight"]["commit"] == "abc1234"
    assert any(o["label"] == "NEEDS-OPERATOR-DECISION" for o in sheet["open_items"]) and len(sheet["corrected"]) == 1
    ledger = Path(cfg.ledger)
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o600
    rec = json.loads(ledger.read_text().splitlines()[-1])
    assert rec["event"] == "defence_sheet" and rec["ts"].endswith("Z")
    assert "DOC_DEFENCE_SHEET" in (repo / "state" / "audit.jsonl").read_text()


def test_cli_counts_with_command(repo, capsys):
    rc = d.main(["claims", str(repo / "docs/README.md")])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 0 and out["count"] >= 4 and out["count_command"].startswith("python -m agentic.doc_refresh_audit claims")
    facts = repo / "facts.json"
    facts.write_text(json.dumps(LIVE_FACTS))
    rc = d.main(["verify", str(facts), str(repo / "docs/README.md")])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])   # config's one-time trust banner may precede it
    assert rc == 0 and out["counts"]["CORRECTED"] == 1
    assert d.main([]) == 2


def test_errors_are_dicts_not_exceptions():
    assert "error" in d.doc_claims_extract(None)  # type: ignore[arg-type]
    cfg = d.DocAuditConfig(write_file=lambda p, t: (_ for _ in ()).throw(OSError("ro")))
    r = d.doc_rewrite_plan("x.md", "x\n", {"claims": []}, cfg, confirmed=True)
    assert r["error"].startswith("write failed") and r["plan"]["edit_count"] == 0
