"""Tracing is optional and must never carry raw personal data (CLAUDE.md rule 4)."""
import json
from contextlib import contextmanager

import pytest
from conftest import CARD

from app import tracing
from app.pipeline import AccountDirectory, run
from app.providers import MockProvider

SENDER = "ops@brightpath.example"
OTHER_EMAIL = "bob.smith@gmail.com"
PHONE = "+1 415 555 0134"


class Recorder:
    """Stands in for langsmith: remembers everything a span would have sent."""

    def __init__(self):
        self.runs = []

    def open(self, name, run_type, inputs, metadata):
        entry = {"name": name, "run_type": run_type, "inputs": inputs, "metadata": metadata, "outputs": None}
        self.runs.append(entry)

        class Run:
            def end(_, outputs=None):
                entry["outputs"] = outputs

        class CM:
            def __exit__(_, *exc):
                entry["error"] = str(exc[1]) if exc[1] else None
                return False
        return CM(), Run()


@pytest.fixture
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key-not-real")
    monkeypatch.setattr(tracing, "_open", r.open)
    return r


MSG = {"channel": "email", "sender": SENDER, "subject": "Export fails",
       "text": f"Export crashes. Card {CARD}, call {PHONE} or write {OTHER_EMAIL}.",
       "source_id": "T1", "auth_results": "dmarc=pass"}


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    called = []
    monkeypatch.setattr(tracing, "_open", lambda *a: called.append(a))
    run(MSG, MockProvider(), AccountDirectory())
    assert called == []


def test_needs_both_flag_and_key(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    assert not tracing.enabled()


def test_one_trace_with_a_span_per_step(rec):
    run(MSG, MockProvider(), AccountDirectory())
    assert [r["name"] for r in rec.runs] == ["triage_request", "resolve_account", "guardrails", "classify", "decide"]
    assert rec.runs[3]["run_type"] == "llm"
    root = rec.runs[0]
    assert root["metadata"]["mode"] == "mock"
    assert root["outputs"]["category"] and "priority" in root["outputs"]
    assert all(r["outputs"] is not None for r in rec.runs)


def test_no_raw_personal_data_reaches_a_trace(rec):
    run(MSG, MockProvider(), AccountDirectory())
    blob = json.dumps(rec.runs, default=str)
    for secret in (CARD, "4111", PHONE, "555 0134", OTHER_EMAIL, SENDER):
        assert secret not in blob, f"{secret!r} leaked into a trace"
    assert "Export crashes" in blob            # the redacted text itself is allowed


def test_senders_own_address_in_the_text_stays_out_of_the_trace(rec):
    out = run({**MSG, "text": f"Export crashes.\nRegards, {SENDER}"}, MockProvider(), AccountDirectory())
    assert SENDER in out["redacted_text"]      # triage itself may see it (docs/specs/guardrails-and-hitl.md)
    assert SENDER not in json.dumps(rec.runs, default=str)


def test_sdk_failure_never_breaks_triage(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "k")

    def boom(*a):
        raise RuntimeError("langsmith is down")
    monkeypatch.setattr(tracing, "_open", boom)
    assert run(MSG, MockProvider(), AccountDirectory())["decision"]["category"]


def test_exception_inside_a_span_still_propagates(rec):
    with pytest.raises(ValueError):
        with tracing.span("x"):
            raise ValueError("real bug")


def test_experiment_scores_have_the_expected_shape():
    import sys
    from conftest import ROOT
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "eval")]
    import langsmith_eval as L
    c = L.load_cases(ROOT / "tests" / "testset.jsonl", None)[0]
    out = L.make_target("mock")({"message": c["message"]})
    assert "_pii_tokens" not in out
    res = L.scores(out, {"expected": c["expected"]})["results"]
    assert res and all(set(r) == {"key", "score"} and r["score"] in (0, 1) for r in res)


# Everything that happens leaves a trace, and a failure leaves a red one.
H = {"Authorization": "Bearer svc"}


@pytest.fixture
def api(rec, tmp_path, monkeypatch):
    import importlib

    from fastapi.testclient import TestClient
    for k, v in {"DATABASE_URL": f"sqlite:///{tmp_path}/t.db", "TRIAGE_SERVICE_TOKEN": "svc", "APPROVER_SLACK_IDS": "U1",
                 "ACTIVE_PHASE": "gated", "PRIMARY_PROVIDER": "mock"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PUBLIC_WEBHOOK_URL", raising=False)
    import app.main as m
    importlib.reload(m)
    return TestClient(m.app, raise_server_exceptions=False), m


def named(rec, name):
    return [r for r in rec.runs if r["name"] == name]


def test_failed_calls_are_red_and_name_the_route_only(rec, api):
    c, m = api
    assert c.post("/v1/ask", json={"question": f"mail {OTHER_EMAIL}"}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/v1/requests/req_nope", headers=H).status_code == 404
    m.STORE.escalations = lambda: 1 / 0
    assert c.get("/v1/escalations", headers=H).status_code == 500
    got = named(rec, "request_failed")
    assert [r["error"] for r in got] == ["HTTP 401", "HTTP 404", "HTTP 500 (ZeroDivisionError)"]
    assert got[1]["inputs"]["route"] == "/v1/requests/{request_id}"
    assert OTHER_EMAIL not in json.dumps(rec.runs) and "wrong" not in json.dumps(rec.runs)


def test_successful_and_console_calls_do_not_add_failures(rec, api):
    c, _ = api
    c.get("/v1/requests", headers=H)
    c.get("/console/nothing-here")
    c.post("/v1/actions/lease", headers=H)
    assert rec.runs == []


def test_approval_and_action_results_are_traced(rec, api):
    c, _ = api
    r = c.post("/v1/intake", headers=H, json={"channel": "email", "sender": "it@helioshealth.example", "source_id": "g1", "thread_key": "t",
               "auth_results": "dmarc=pass", "text": "Production is down for all users since 9am, nobody can log in. No workaround."}).json()
    c.post(f"/v1/requests/{r['id']}/decision", headers=H, json={"approver": "U1", "outcome": "approved", "reason": f"ask {OTHER_EMAIL}"})
    ready = c.post("/v1/actions/lease", headers=H).json()
    c.post(f"/v1/actions/{ready[0]['id']}/result", headers=H, json={"status": "failed", "error": f"cannot mail {OTHER_EMAIL}"})
    assert named(rec, "approval_decision")[0]["inputs"]["outcome"] == "approved"
    assert named(rec, "actions_leased")[0]["outputs"]["count"] == len(ready)
    assert "cannot mail" in named(rec, "action_result")[0]["error"]
    assert OTHER_EMAIL not in json.dumps(rec.runs, default=str)


def test_n8n_failures_are_recorded_redacted_and_need_the_token(rec, api):
    c, _ = api
    body = {"workflow": "06 Ask the data", "node": "Slack: reply in thread", "message": f"not_in_channel {OTHER_EMAIL}"}
    assert c.post("/v1/workflow-errors", json=body).status_code == 401
    assert named(rec, "n8n_workflow_failed") == []
    assert c.post("/v1/workflow-errors", json=body, headers=H).json() == {"recorded": True}
    run_ = named(rec, "n8n_workflow_failed")[0]
    assert "not_in_channel" in run_["error"] and OTHER_EMAIL not in run_["error"]


def test_error_workflow_reports_to_the_service_even_if_slack_is_down():
    from conftest import ROOT
    wf = json.loads((ROOT / "n8n/workflows/05-error-handler.json").read_text(encoding="utf-8"))
    after = [t["node"] for t in wf["connections"]["On workflow error"]["main"][0]]
    assert after == ["Service: record failure"]                    # before Slack: a failed Slack step stops the workflow
    node = next(n for n in wf["nodes"] if n["name"] == "Service: record failure")
    assert node["parameters"]["url"].startswith("=http") and "$('Config')" not in node["parameters"]["url"] and node["onError"] == "continueRegularOutput"


def test_address_check_reports_only_changes(rec):
    from app.address_check import Watch
    answers = iter([None, None, "HTTP 530", None, "HTTP 530", "HTTP 530", "HTTP 530", None])
    w = Watch("https://x.example", check=lambda url: next(answers))
    for _ in range(8):
        w.step()
    assert [r["outputs"]["reachable"] for r in rec.runs] == [True, False, True]      # one slow answer is not an outage
    assert "HTTP 530" in rec.runs[1]["error"] and rec.runs[0]["error"] is None


def test_address_check_is_off_without_a_public_address(rec, monkeypatch):
    from app import address_check
    for url in ("", "http://127.0.0.1:5678/"):
        monkeypatch.setenv("PUBLIC_WEBHOOK_URL", url)
        assert address_check.start() is None


def test_claudes_tool_calls_are_traced_without_ticket_text(rec):
    import asyncio

    from ticketsrc.mcp_server import build_server
    srv = build_server("jira")
    asyncio.run(srv.call_tool("search_tickets", {"text": "login", "limit": 5}))
    r = named(rec, "jira.search_tickets")[0]
    assert r["run_type"] == "tool" and r["outputs"]["rows"] > 0
    assert r["inputs"]["limit"] == 5 and r["inputs"]["text"] == "(hidden)"
    assert "login" not in json.dumps(rec.runs)


def test_env_file_gives_only_langsmith_settings(tmp_path, monkeypatch):
    import os
    for k in ("LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT", "REDIS_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "mine")
    f = tmp_path / ".env"
    f.write_text("REDIS_PASSWORD=x\nLANGSMITH_API_KEY=k   # note\nLANGSMITH_ENDPOINT=   # blank\nLANGSMITH_AGENT_ID=other\n", encoding="utf-8")
    tracing.load_env(f)
    got = os.environ.pop("LANGSMITH_API_KEY", None)
    assert got == "k" and "LANGSMITH_ENDPOINT" not in os.environ and "REDIS_PASSWORD" not in os.environ
    assert os.environ["LANGSMITH_AGENT_ID"] == "mine"


def test_scoring_falls_back_when_langsmith_cannot_load(monkeypatch, capsys):
    import sys

    from conftest import ROOT
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "eval")]
    import langsmith_eval as L
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key-not-real")
    monkeypatch.setitem(sys.modules, "langsmith", None)              # importing it now raises ImportError
    monkeypatch.setattr(sys, "argv", ["langsmith_eval.py", "--limit", "3"])
    assert L.main() == 0
    out = capsys.readouterr().out
    assert "Scoring here instead" in out and "3 cases" in out
