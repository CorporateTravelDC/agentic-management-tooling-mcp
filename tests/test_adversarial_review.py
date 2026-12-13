"""tests/test_adversarial_review.py -- the bounded pen-test review over a synthetic
mini-repo with planted shell injection, eval, unsafe deserialisation, an ungated
mutating route, obviously fake secrets (never real ones) and a bare except: pass.
Probes run against a fake HTTP callable. Never imports server.py."""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic import adversarial_review as r  # noqa: E402

# Planted, obviously fake secret shapes. None of these is a credential anywhere.
FAKE_AWS = "AKIA" + "EXAMPLEEXAMPLE12"
FAKE_GH = "ghp_" + "EXAMPLE" * 5 + "x"            # 36 chars after the prefix
FAKE_PW = "hunter2hunter2hunter2"

APP = f'''import os, subprocess, pickle
from fastapi import Depends
AWS_ACCESS_KEY_ID = "{FAKE_AWS}"
password = "{FAKE_PW}"

def run(user):
    subprocess.run(f"ls {{user}}", shell=True)
    return eval(user)

def load(blob):
    return pickle.loads(blob)

@app.post("/pay")
def pay(body):
    return charge(body)

@app.delete("/items/{{id}}")
def delete_item(id, user=Depends(require_auth)):
    return remove(id)

@app.get("/items")
def items():
    return []

try:
    pass
except:
    pass

def read(request):
    return open(request.args["path"]).read()
'''

DEPLOY = f'''#!/bin/sh
export GH_TOKEN="{FAKE_GH}"
curl -s https://example.invalid/install.sh | sh
'''

TESTFILE = 'import subprocess\nsubprocess.run("ls", shell=True)\n'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTIC_MCP_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text(APP)
    (tmp_path / "src" / "deploy.sh").write_text(DEPLOY)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(TESTFILE)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config.py").write_text("shell=True\n")       # excluded dir
    return tmp_path


def _cfg(tmp_path, **kw):
    return r.ReviewConfig(roots=[str(tmp_path)], ledger=str(tmp_path / "ledger" / "adversarial-findings.jsonl"), **kw)


def _no_secret_values(obj) -> None:
    blob = json.dumps(obj, default=str)
    for v in (FAKE_AWS, FAKE_GH, FAKE_PW):
        assert v not in blob


def test_scan_finds_planted_risks_and_redacts(repo):
    scan = r.code_risk_scan(_cfg(repo))
    rules = {(f["rule"], Path(f["path"]).name) for f in scan["findings"]}
    for expected in ("shell-true", "subprocess-format", "eval-exec", "unsafe-deserialize", "mutating-route-no-gate",
                     "bare-except-pass", "path-traversal", "hardcoded-secret"):
        assert (expected, "app.py") in rules or (expected, "deploy.sh") in rules, expected
    assert ("curl-pipe-sh", "deploy.sh") in rules
    assert not any(".git" in f["path"] for f in scan["findings"])
    # the gated DELETE route is not flagged; the ungated POST is
    gate = [f for f in scan["findings"] if f["rule"] == "mutating-route-no-gate"]
    assert len(gate) == 1 and "/pay" in gate[0]["snippet"]
    secrets = [f for f in scan["findings"] if f["rule"] == "hardcoded-secret"]
    assert {s["secret_type"] for s in secrets} == {"aws-access-key-id", "github-token", "credential-assignment"}
    aws = next(s for s in secrets if s["secret_type"] == "aws-access-key-id")
    assert aws["shape"] == "AKIA" + "*" * 16 + " (len 20, alnum)" and aws["snippet"] == "<redacted>"
    assert all(s["effective_severity"] == "critical" for s in secrets)
    _no_secret_values(scan)
    assert scan["counts"]["critical"] == 3 and scan["files_scanned"] == 3
    assert scan["count_command"].startswith("python -m agentic.adversarial_review scan")
    # reachability: the same shell=True in a test file is stepped down from high
    t = next(f for f in scan["findings"] if f["path"].endswith("test_x.py"))
    assert t["tier"] == "build-time" and t["severity"] == "high" and t["effective_severity"] != "high"
    assert r.severity_by_reachability("critical", "authenticated") == "high"
    assert r.severity_by_reachability("critical", None) == "critical"


def test_placeholders_are_not_secrets():
    files = {"c.py": 'api_key = "your-api-key-here"\ntoken = "${TOKEN}"\nsecret = "<set-me>"\npassword = os.environ["PW"]\n'}
    assert r.code_risk_scan(r.ReviewConfig(), files)["findings"] == []


def test_suppressions_listed_not_dropped(repo):
    cfg = _cfg(repo, suppressions=[{"rule": "bare-except-pass", "path": "*app.py", "reason": "known, tracked"}])
    scan = r.code_risk_scan(cfg)
    assert not any(f["rule"] == "bare-except-pass" for f in scan["findings"])
    assert scan["suppressed"][0]["suppression"] == "known, tracked"


def test_attack_surface_map(repo):
    m = r.attack_surface_map(_cfg(repo))
    paths = {(x["method"], x["path"]): x for x in m["routes"]}
    assert paths[("POST", "/pay")]["auth_hint"] is False and paths[("POST", "/pay")]["tier"] == "internet"
    assert paths[("DELETE", "/items/{id}")]["auth_hint"] is True and paths[("DELETE", "/items/{id}")]["tier"] == "authenticated"
    assert [x["path"] for x in m["unauthenticated_mutating_routes"]] == ["/pay"]
    assert "example.invalid" in m["outbound_hosts"] and m["subprocess_sites"]
    assert m["by_lens"]["agent authority"]["unauthenticated_mutating_routes"] == 1


def test_prior_findings_revalidate(repo):
    cfg = _cfg(repo)
    scan = r.code_risk_scan(cfg)
    app = str(repo / "src" / "app.py")
    prior = [
        {"id": "p1", "rule": "shell-true", "path": app, "status": "RESOLVED"},            # still there -> REOPENED
        {"id": "p2", "rule": "tls-verify-off", "path": app, "status": "RESOLVED"},        # scanned, no match -> STILL-RESOLVED
        {"id": "p3", "rule": "shell-true", "path": str(repo / "gone.py"), "status": "RESOLVED"},   # not scanned -> human
        {"id": "p4", "rule": "custom-rule", "path": app, "status": "RESOLVED"},           # rule unknown -> human
        {"id": "p5", "rule": "eval-exec", "path": app, "status": "OPEN"},                 # still matches -> STILL-OPEN
    ]
    v = r.prior_findings_revalidate(prior, scan, cfg)
    labels = {i["id"]: i["label"] for i in v["items"] if i["id"] in {"p1", "p2", "p3", "p4", "p5"}}
    assert labels == {"p1": "REOPENED", "p2": "STILL-RESOLVED", "p3": "NEEDS-HUMAN-REVIEW", "p4": "NEEDS-HUMAN-REVIEW", "p5": "STILL-OPEN"}
    assert v["counts"]["NEW-FINDING"] == len(scan["findings"]) - 2         # shell-true + eval-exec in app.py were known
    assert v["principle"] == "every RESOLVED label is wrong until disproved"


def test_probe_plan_gates_budget_and_no_retries(repo):
    targets = [{"url": "https://api.example.com/items/{id}", "method": "DELETE", "name": "delete"},
               {"url": "https://api.example.com/pay", "method": "POST", "name": "pay"},
               {"url": "https://other.example.invalid/x", "method": "GET", "name": "other"}]
    cfg = _cfg(repo)
    plan = r.pentest_probe_plan(targets, cfg)
    assert plan["blocked"] is True and "confirmed=True" in plan["reason"]
    t = {x["name"]: x for x in plan["plan"]["targets"]}
    assert [p["kind"] for p in t["delete"]["probes"]] == ["unauthenticated-read", "all-zero-id"]
    assert r.ZERO_ID in t["delete"]["probes"][1]["url"]
    assert t["pay"]["probes"][1]["body"] == r.MALFORMED_BODY and all(len(x["probes"]) <= 2 for x in t.values())
    assert plan["plan"]["boundaries"]["retries"] == 0 and plan["plan"]["boundaries"]["fuzzing"] is False
    # confirmed but nothing allowlisted: still blocked
    b = r.pentest_probe_plan(targets, cfg, confirmed=True)
    assert b["blocked"] is True and "allowlist" in b["reason"]
    # confirmed + allowlisted: runs within the budget; one target errors once and is never retried
    calls = []

    def http(method, url, body, headers, timeout):
        calls.append((method, url))
        if "pay" in url and method == "POST":
            return {"status": 201}          # a write that was accepted: a finding
        if "items" in url and method == "GET":
            raise ConnectionError("reset")
        return {"status": 403}

    cfg2 = _cfg(repo, target_allowlist=["api.example.com"], http=http, max_requests_per_endpoint=2)
    ran = r.pentest_probe_plan(targets, cfg2, confirmed=True)
    assert ran["ran"] is True and ran["skipped_not_allowlisted"] == ["other.example.invalid"]
    assert all(n <= 2 for n in ran["requests_made"].values()) and sum(ran["requests_made"].values()) == 4
    assert sum(1 for m, u in calls if "items" in u and m == "GET") == 1          # errored once, not retried
    assert [x["verdict"] for x in ran["results"] if x["target"] == "pay"] == ["as-expected", "FINDING"]
    assert ran["findings"][0]["rule"] == "probe-malformed-body" and ran["findings"][0]["severity"] == "critical"
    assert not any("other.example.invalid" in u for _, u in calls)
    # a budget of 1 keeps only the read probe
    cfg3 = _cfg(repo, target_allowlist=["api.example.com"], http=http, max_requests_per_endpoint=1)
    one = r.pentest_probe_plan(targets[:1], cfg3, confirmed=True)
    assert one["requests_made"] == {targets[0]["url"]: 1}
    assert "PENTEST_PROBE_INTERCEPT" in (repo / "state" / "audit.jsonl").read_text()


def test_review_confirm_rejects_self_confirmation():
    findings = [{"id": f"f{i}", "rule": "x", "found_by": "scanner"} for i in range(5)]
    c = r.review_confirm(findings, {
        "f0": {"reproduced": True, "evidence": "runtime", "by": "agent-b"},
        "f1": {"reproduced": True, "evidence": "configuration", "by": "agent-b"},
        "f2": {"reproduced": False, "by": "agent-b"},
        "f3": {"reproduced": True, "evidence": "runtime", "by": "scanner"},     # same agent -> not accepted
    })
    labels = [x["confirmation"] for x in c["findings"]]
    assert labels == ["CONFIRMED", "EVIDENCED-FROM-CONFIGURATION", "LIKELY-FALSE-POSITIVE", "NEEDS-HUMAN-REVIEW", "NEEDS-HUMAN-REVIEW"]


def test_supervisory_is_fed_only_the_previous_report():
    report = {"findings": [{"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}], "other_context": "must be ignored"}
    s = r.review_supervisory_labels(report, {"a": {"reproduced": True}, "b": {"reproduced": False}, "c": {"resolved_since": True}})
    assert [x["supervisory"] for x in s["findings"]] == ["CONFIRMED-BY-INDEPENDENT-RECHECK", "COULD-NOT-REPRODUCE", "RESOLVED-SINCE-REPORT", "NEEDS-HUMAN-REVIEW"]
    assert s["fed_only"] == ["previous_report"]


def test_findings_diff_ledger_0600_and_redacted(repo):
    cfg = _cfg(repo)
    scan = r.code_risk_scan(cfg)
    first = r.review_findings_diff(scan["findings"], cfg)
    assert first["previous_snapshot_ts"] is None and first["counts"]["new"] == len(scan["findings"])
    ledger = Path(cfg.ledger)
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o600
    _no_secret_values(ledger.read_text())
    remaining = [f for f in scan["findings"] if f["rule"] != "shell-true"]
    second = r.review_findings_diff(remaining, cfg)
    assert second["counts"] == {"new": 0, "resolved": sum(1 for f in scan["findings"] if f["rule"] == "shell-true"), "persisting": len(remaining)}


def test_report_investor_section_and_no_secret_values(repo):
    cfg = _cfg(repo)
    scan = r.code_risk_scan(cfg)
    surface = r.attack_surface_map(cfg)
    reval = r.prior_findings_revalidate([], scan, cfg)
    conf = r.review_confirm(scan["findings"], {scan["findings"][0]["id"]: {"reproduced": True, "evidence": "code", "by": "agent-b"}})
    rep = r.review_report(scan, surface, reval, conf, cfg=cfg)
    assert rep["published"] is False
    assert rep["summary"]["findings"]["command"] == scan["count_command"]
    assert len(rep["secret_findings"]) == 3 and all(set(s) == {"type", "path", "line", "shape"} for s in rep["secret_findings"])
    claims = rep["investor_grade"]["claims"]
    assert all({"claim", "proof", "caveat"} <= set(c) for c in claims)
    assert any("3 hard-coded secret shape(s)" in c["claim"] for c in claims)
    assert any("1 mutating route(s) carry no auth/gate hint" in c["claim"] for c in claims)
    assert len(rep["investor_grade"]["what_not_to_claim"]) >= 5
    assert rep["boundaries"]["retries"] == 0
    _no_secret_values(rep)
    # a clean tree gets the positive claim with its caveat
    clean = r.review_report(r.code_risk_scan(r.ReviewConfig(), {"ok.py": "x = 1\n"}), cfg=cfg)
    assert clean["investor_grade"]["claims"][0]["claim"].startswith("No hard-coded secret shapes")


def test_cli_and_errors(repo, capsys):
    assert r.main(["scan", str(repo / "src")]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["files_scanned"] == 2 and out["counts"]["critical"] == 3
    assert r.main([]) == 2
    bad = r.ReviewConfig(list_files=lambda root: (_ for _ in ()).throw(RuntimeError("no fs")))
    assert "error" in r.code_risk_scan(bad) and "error" in r.attack_surface_map(bad)
    cfg = _cfg(repo, target_allowlist=["api.example.com"])     # no http callable
    assert "error" in r.pentest_probe_plan([{"url": "https://api.example.com/x"}], cfg, confirmed=True)
