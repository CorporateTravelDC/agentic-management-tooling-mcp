"""tests/test_assurance_sweep.py -- the four sweep orderings with fake stage
runners: hand-off rule, checkpoints, rollout gating of re-validation stages, the
mandatory supervisory pass, readiness scoring and the 0600 ledger. Never imports
server.py."""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic import assurance_sweep as s  # noqa: E402


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTIC_MCP_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


def _runners(seen: list, critical: int = 0, high: int = 0):
    """Runners that record what they were handed and return labeled results."""
    def preflight(handoff, ctx):
        seen.append((handoff["stage"], handoff)); return {"preflight": {"commit": "abc1234", "committed_is_running": True}}

    def docs(handoff, ctx):
        seen.append((handoff["stage"], handoff))
        return {"claims": [{"id": f"d:h{i}", "text": f"holds {i}", "label": "HOLDS"} for i in range(7)] + [
            {"id": "d:2", "text": "fixed", "label": "CORRECTED", "corrections": [{"doc_value": 1, "live_value": 2}]},
            {"id": "d:3", "text": "unknown", "label": "UNVERIFIED"},
            {"id": "d:4", "text": "policy", "label": "NEEDS-OPERATOR-DECISION"},
        ], "raw_notes": "must not travel forward", "secret_blob": "must not travel forward"}

    def pentest(handoff, ctx):
        seen.append((handoff["stage"], handoff))
        f = [{"id": "f:1", "rule": "shell-true", "path": "a.py", "line": 1, "effective_severity": "medium", "confirmation": "CONFIRMED"},
             {"id": "f:2", "rule": "debug-on", "path": "a.py", "line": 2, "effective_severity": "low", "confirmation": "LIKELY-FALSE-POSITIVE"}]
        f += [{"id": f"c:{i}", "rule": "hardcoded-secret", "path": "k.py", "line": i, "effective_severity": "critical", "confirmation": "CONFIRMED"} for i in range(critical)]
        f += [{"id": f"h:{i}", "rule": "eval-exec", "path": "k.py", "line": i, "effective_severity": "high", "confirmation": "CONFIRMED"} for i in range(high)]
        return {"findings": f}

    def attack_docs(handoff, ctx):
        seen.append((handoff["stage"], handoff))
        return {"claims": [dict(i, label="HOLDS") for i in handoff["previous"]["items"]], "round": {"dry": True, "done": True}}

    def supervisory(handoff, ctx):
        seen.append((handoff["stage"], handoff))
        items = [dict(i, supervisory="CONFIRMED-BY-INDEPENDENT-RECHECK") for i in handoff["previous"]["items"]]
        return {"items": items}

    return {"preflight": preflight, "docs": docs, "pentest": pentest, "pentest_revalidate": pentest,
            "attack_docs": attack_docs, "docs_revalidate": docs, "supervisory": supervisory}


def test_sequence_constants():
    assert set(s.SEQUENCES) == {"pentest_first", "docs_first", "docs_first_revalidated", "pentest_first_revalidated"}
    assert s.SEQUENCE_PENTEST_FIRST == ("preflight", "pentest", "docs", "supervisory")
    assert s.SEQUENCE_DOCS_FIRST == ("preflight", "docs", "pentest", "attack_docs", "supervisory")
    assert s.SEQUENCE_DOCS_FIRST_REVALIDATED == ("preflight", "docs", "pentest", "docs", "pentest_revalidate", "supervisory")
    assert s.SEQUENCE_PENTEST_FIRST_REVALIDATED == ("preflight", "pentest", "docs", "pentest_revalidate", "docs", "supervisory")
    for seq in s.SEQUENCES.values():
        assert seq[0] == "preflight" and seq[-1] == "supervisory" and seq.count("supervisory") == 1


def test_plan_validates_sequence():
    plan = s.assurance_sweep_plan(s.SweepConfig(sequence=s.SEQUENCE_DOCS_FIRST, name="docs_first", runners=_runners([])))
    assert plan["valid"] and [st["kind"] for st in plan["stages"]] == list(s.SEQUENCE_DOCS_FIRST)
    assert plan["stages"][1]["receives"] == "verified output of stage 0 (preflight) only"
    assert plan["stages"][3]["boundaries"]["retries"] == 0 and plan["stages"][3]["checkpoint_after"] is True
    assert plan["stages"][-1]["checkpoint_after"] is False and plan["stages"][-1]["mandatory"]
    bad = s.assurance_sweep_plan(s.SweepConfig(sequence=("preflight", "docs")))
    assert not bad["valid"] and "supervisory" in bad["errors"][0]
    worse = s.assurance_sweep_plan(s.SweepConfig(sequence=("docs", "supervisory", "bogus")))
    assert len(worse["errors"]) == 3
    assert "error" in s.assurance_sweep_run(s.SweepConfig(sequence=("preflight", "docs")))
    rv = s.assurance_sweep_plan(s.SweepConfig(sequence=s.SEQUENCE_DOCS_FIRST_REVALIDATED))
    assert [st["kind"] for st in rv["stages"] if st["requires_rollout_confirmed"]] == ["pentest_revalidate"]


def test_checkpoints_stop_after_every_stage():
    seen = []
    cfg = s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, name="pentest_first", runners=_runners(seen))
    r1 = s.assurance_sweep_run(cfg)
    assert r1["paused"] is True and r1["checkpoint"] == {"after_index": 0, "after_kind": "preflight"} and r1["next"] == "pentest"
    # calling again without approval does not advance
    r1b = s.assurance_sweep_run(cfg, r1["state"])
    assert r1b["paused"] and r1b["reason"].startswith("checkpoint not approved") and len(seen) == 1
    r2 = s.assurance_sweep_run(cfg, r1["state"], approve_checkpoint=True)
    assert r2["paused"] and r2["next"] == "docs" and len(seen) == 2
    r3 = s.assurance_sweep_run(cfg, r2["state"], approve_checkpoint=True)
    r4 = s.assurance_sweep_run(cfg, r3["state"], approve_checkpoint=True)
    assert r4["done"] is True and r4["report"]["label"] in ("GO", "MARGINAL", "NO-GO")
    assert [k for k, _ in seen] == ["preflight", "pentest", "docs", "supervisory"]
    # a finished sweep stays finished
    again = s.assurance_sweep_run(cfg, r4["state"])
    assert again["done"] and len(seen) == 4
    # auto-approve runs straight through
    seen2 = []
    auto = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=_runners(seen2), auto_approve_checkpoints=True))
    assert auto["done"] and len(seen2) == 4


def test_handoff_carries_only_verified_output():
    seen = []
    cfg = s.SweepConfig(sequence=s.SEQUENCE_DOCS_FIRST, name="docs_first", runners=_runners(seen), auto_approve_checkpoints=True)
    out = s.assurance_sweep_run(cfg)
    assert out["done"]
    handoffs = dict(seen)
    assert handoffs["preflight"]["previous"] is None
    docs_prev = handoffs["docs"]["previous"]
    assert docs_prev["from_stage"] == "preflight" and docs_prev["preflight"]["commit"] == "abc1234"
    pentest_prev = handoffs["pentest"]["previous"]
    assert pentest_prev["from_stage"] == "docs"
    assert {i["label"] for i in pentest_prev["items"]} == {"HOLDS", "CORRECTED"}      # UNVERIFIED / NEEDS-OPERATOR-DECISION held back
    assert "raw_notes" not in json.dumps(pentest_prev) and "secret_blob" not in json.dumps(pentest_prev)
    attack_prev = handoffs["attack_docs"]["previous"]
    assert attack_prev["from_stage"] == "pentest" and [i["id"] for i in attack_prev["items"]] == ["f:1"]   # the LIKELY-FALSE-POSITIVE one is not handed on
    assert handoffs["attack_docs"]["boundaries"]["fuzzing"] is False
    sup_prev = handoffs["supervisory"]["previous"]
    assert sup_prev["from_stage"] == "attack_docs" and sup_prev["count"] == 1 and "docs" not in json.dumps(sup_prev["items"])
    assert out["state"]["completed"][-1]["kind"] == "supervisory"


def test_revalidation_waits_for_rollout_confirmed():
    for name in ("docs_first_revalidated", "pentest_first_revalidated"):
        seen = []
        cfg = s.SweepConfig(sequence=s.SEQUENCES[name], name=name, runners=_runners(seen), auto_approve_checkpoints=True)
        out = s.assurance_sweep_run(cfg)
        assert out["blocked"] is True and "rollout_confirmed=True" in out["reason"]
        assert [k for k, _ in seen] == list(s.SEQUENCES[name][: s.SEQUENCES[name].index("pentest_revalidate")])
        # the operator confirms the rollout; the same state resumes and finishes
        cfg.rollout_confirmed = True
        done = s.assurance_sweep_run(cfg, out["state"])
        assert done["done"] and [k for k, _ in seen] == list(s.SEQUENCES[name])
        gate = [e for e in done["state"]["completed"] if e["kind"] == "pentest_revalidate"]
        assert gate[0]["rollout_confirmed"] is True
        assert done["report"]["readiness"]["factors"][-1]["name"] == "rollout_gate_respected"
        assert done["report"]["readiness"]["factors"][-1]["status"] == "OK"


def test_runner_errors_and_blocks_propagate():
    seen = []
    runners = _runners(seen)
    cfg = s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners={"preflight": runners["preflight"]}, auto_approve_checkpoints=True)
    out = s.assurance_sweep_run(cfg)
    assert out["error"] == "no runner for stage 1 (pentest)" and out["state"]["next_index"] == 1
    runners["pentest"] = lambda h, c: {"error": "scan failed"}
    assert "scan failed" in s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=runners, auto_approve_checkpoints=True))["error"]
    runners["pentest"] = lambda h, c: {"blocked": True, "reason": "needs confirmed=True", "plan": {}}
    b = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=runners, auto_approve_checkpoints=True))
    assert b["blocked"] and "needs confirmed=True" in b["reason"]
    runners["pentest"] = lambda h, c: (_ for _ in ()).throw(RuntimeError("boom"))
    assert "RuntimeError" in s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=runners, auto_approve_checkpoints=True))["error"]


def test_report_readiness_labels(state_dir, tmp_path):
    ledger = tmp_path / "ledger" / "assurance-findings.jsonl"
    clean = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, name="pentest_first", runners=_runners([]),
                                                auto_approve_checkpoints=True, ledger=str(ledger)))
    rep = clean["report"]
    assert rep["label"] == "GO" and rep["published"] is False and rep["sequence"] == list(s.SEQUENCE_PENTEST_FIRST)
    assert rep["counts"]["claims"] == {"HOLDS": 7, "CORRECTED": 1, "UNVERIFIED": 1, "NEEDS-OPERATOR-DECISION": 1}   # counted once, not per stage
    assert rep["counts"]["severity"]["medium"] == 1 and len(rep["stages"]) == 4
    # a critical finding makes it NO-GO; a few highs are MARGINAL
    bad = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=_runners([], critical=1), auto_approve_checkpoints=True, ledger=str(ledger)))
    assert bad["report"]["label"] == "NO-GO"
    marg = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=_runners([], high=3), auto_approve_checkpoints=True, ledger=str(ledger)))
    assert marg["report"]["label"] == "MARGINAL"
    # an unfinished sweep is never GO
    partial = s.assurance_sweep_run(s.SweepConfig(sequence=s.SEQUENCE_PENTEST_FIRST, runners=_runners([]), ledger=str(ledger)))
    assert s.assurance_sweep_report(partial["state"])["label"] == "NO-GO"
    # ledger: 0600, stage + report events, no raw stage payloads
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o600
    events = [json.loads(l) for l in ledger.read_text().splitlines()]
    assert {e["event"] for e in events} == {"stage", "report"}
    assert all("must not travel forward" not in json.dumps(e) for e in events)
    assert sum(1 for e in events if e["event"] == "stage" and e["sweep"] == "pentest_first") >= 4
    audit = (state_dir / "audit.jsonl").read_text()
    assert "ASSURANCE_STAGE" in audit and "ASSURANCE_REPORT" in audit and "ASSURANCE_ROLLOUT_GATE" not in audit


def test_cli(capsys):
    assert s.main(["plan", "docs_first"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["valid"] and out["sequence"] == list(s.SEQUENCE_DOCS_FIRST)
    assert s.main(["plan", "nope"]) == 2
