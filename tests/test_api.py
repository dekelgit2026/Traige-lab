"""The service end to end, with SQLite and the keyword model: idempotent intake,
approvals, execution leases, retries, follow-ups, escalation, kill switch, Twilio."""
import base64
import hashlib
import hmac
import importlib
import json
import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

H = {"Authorization": "Bearer svc"}
A = {"Authorization": "Bearer adm"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    monkeypatch.setenv("TRIAGE_SERVICE_TOKEN", "svc")
    monkeypatch.setenv("TRIAGE_ADMIN_TOKEN", "adm")
    monkeypatch.setenv("APPROVER_SLACK_IDS", "U-LEAD1,U-LEAD2")
    monkeypatch.setenv("ACTIVE_PHASE", "gated")
    monkeypatch.setenv("PRIMARY_PROVIDER", "mock")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twtok")
    monkeypatch.setenv("TWILIO_WEBHOOK_PUBLIC_URL", "https://triage.yourco.example/v1/webhooks/twilio")
    import app.main as m
    importlib.reload(m)
    return TestClient(m.app), m


def bug(source="g1", thread="t1", sender="it@helioshealth.example", text="Production is down for all users since 9am, nobody can log in. No workaround."):
    return {"source_id": source, "channel": "email", "sender": sender, "text": text, "thread_key": thread,
            "auth_results": "dmarc=pass"}


def test_auth_required(client):
    c, _ = client
    assert c.post("/v1/intake", json=bug()).status_code == 401


def test_intake_is_idempotent(client):
    c, _ = client
    a = c.post("/v1/intake", json=bug(), headers=H).json()
    b = c.post("/v1/intake", json=bug(), headers=H).json()
    assert b["duplicate"] and a["id"] == b["id"]
    assert len(b["actions"]) == len(a["actions"])


def test_internal_actions_run_before_approval_external_wait(client):
    c, _ = client
    r = c.post("/v1/intake", json=bug(), headers=H).json()
    st = {a["type"]: a["status"] for a in r["actions"]}
    assert r["status"] == "pending_approval"
    assert st["jira.create_issue"] == "awaiting_approval"
    assert st["pagerduty.trigger"] == "ready"            # real P1 severity pages now
    assert st["customer.ack"] == "ready"


def test_only_listed_approvers_and_reason_rules(client):
    c, _ = client
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    assert c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-RANDOM", "outcome": "approved"}, headers=H).status_code == 403
    assert c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "rejected"}, headers=H).status_code == 422
    r = c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved"}, headers=H).json()
    assert r["changed"]
    again = c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD2", "outcome": "approved"}, headers=H).json()
    assert not again["changed"]                          # second click is a no-op
    full = c.get(f"/v1/requests/{rid}", headers=H).json()
    assert full["approvals"][0]["approver"] == "U-LEAD1"


def test_execution_order_retries_and_completion(client):
    c, _ = client
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved"}, headers=H)
    leased = c.post("/v1/actions/lease", headers=H).json()
    types = {a["type"] for a in leased}
    assert "jira.create_issue" in types and "slack.post" not in types   # the post waits for the ticket
    jira = next(a for a in leased if a["type"] == "jira.create_issue")
    assert c.post(f"/v1/actions/{jira['id']}/result", json={"status": "failed", "error": "timeout"}, headers=H).json()["status"] == "ready"
    jira2 = next(a for a in c.post("/v1/actions/lease", headers=H).json() if a["type"] == "jira.create_issue")
    assert jira2["id"] == jira["id"] and jira2["attempts"] == 2          # same idempotency key on retry
    c.post(f"/v1/actions/{jira['id']}/result", json={"status": "done", "external_id": "SUP-12"}, headers=H)
    post = [a for a in c.post("/v1/actions/lease", headers=H).json() if a["type"] == "slack.post"]
    assert post
    for a in c.get(f"/v1/requests/{rid}", headers=H).json()["actions"]:
        if a["status"] in ("ready", "running"):
            c.post(f"/v1/actions/{a['id']}/result", json={"status": "done"}, headers=H)
    assert c.get(f"/v1/requests/{rid}", headers=H).json()["status"] == "done"


def test_failed_after_three_attempts_surfaces(client):
    c, _ = client
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved"}, headers=H)
    for _ in range(3):
        j = next(a for a in c.post("/v1/actions/lease", headers=H).json() if a["type"] == "jira.create_issue")
        c.post(f"/v1/actions/{j['id']}/result", json={"status": "failed", "error": "403"}, headers=H)
    esc = c.get("/v1/escalations", headers=H).json()
    assert any(e["kind"] == "action_failed" for e in esc)


def test_follow_up_comments_on_existing_ticket(client):
    c, _ = client
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved"}, headers=H)
    for a in c.post("/v1/actions/lease", headers=H).json():
        c.post(f"/v1/actions/{a['id']}/result", json={"status": "done", "external_id": "SUP-77" if a["type"] == "jira.create_issue" else None}, headers=H)
    r = c.post("/v1/intake", json=bug(source="g2", text="Any update? The sync is still failing."), headers=H).json()
    types = [a["type"] for a in r["actions"]]
    assert "jira.add_comment" in types and "jira.create_issue" not in types
    assert next(a for a in r["actions"] if a["type"] == "jira.add_comment")["payload"]["issue_key"] == "SUP-77"


def test_edit_before_approve_replans(client):
    c, _ = client
    rid = c.post("/v1/intake", json=bug(sender="ops@brightpath.example", text="Typo on the settings page."), headers=H).json()["id"]
    r = c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved",
                                                       "edits": {"priority": "P2"}, "reason": "Typo is in the legal notice"}, headers=H)
    assert r.status_code == 200
    full = c.get(f"/v1/requests/{rid}", headers=H).json()
    jira = [a for a in full["actions"] if a["type"] == "jira.create_issue" and a["status"] in ("ready", "held")]
    assert jira and jira[0]["payload"]["priority"] == "P2" and full["priority"] == "P2"


def test_p1_approval_escalates(client):
    c, m = client
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    from sqlalchemy import update
    from app.store import now, requests
    with m.STORE.engine.begin() as conn:
        conn.execute(update(requests).where(requests.c.id == rid).values(approval_due_at=now() - timedelta(minutes=20)))
    esc = c.get("/v1/escalations", headers=H).json()
    assert esc[0]["level"] == "page_approver"


def test_kill_switch_holds_and_releases(client):
    c, _ = client
    assert c.put("/v1/admin/settings", json={"actor": "U-LEAD1", "writes_enabled": False, "confirm": "nope"}, headers=A).status_code == 422
    c.put("/v1/admin/settings", json={"actor": "U-LEAD1", "writes_enabled": False, "confirm": "stop writes"}, headers=A)
    rid = c.post("/v1/intake", json=bug(), headers=H).json()["id"]
    c.post(f"/v1/requests/{rid}/decision", json={"approver": "U-LEAD1", "outcome": "approved"}, headers=H)
    st = {a["type"]: a["status"] for a in c.get(f"/v1/requests/{rid}", headers=H).json()["actions"]}
    assert st["jira.create_issue"] == "held"
    c.put("/v1/admin/settings", json={"actor": "U-LEAD1", "writes_enabled": True, "confirm": "resume writes"}, headers=A)
    assert c.post("/v1/admin/release-held?actor=U-LEAD1", headers=A).json()["released"] >= 1


def test_phase_change_needs_admin_and_confirmation(client):
    c, _ = client
    assert c.put("/v1/admin/settings", json={"actor": "x", "phase": "assisted", "confirm": "assisted"}, headers=H).status_code == 401
    assert c.put("/v1/admin/settings", json={"actor": "x", "phase": "assisted"}, headers=A).status_code == 422
    assert c.put("/v1/admin/settings", json={"actor": "x", "phase": "assisted", "confirm": "assisted"}, headers=A).json()["phase"] == "assisted"


def _sign(url, params, token="twtok"):
    data = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def test_twilio_rejects_bad_signature_and_foreign_media(client):
    c, m = client
    url = "https://triage.yourco.example/v1/webhooks/twilio"
    p = {"From": "whatsapp:+15550100303", "MessageSid": "SM1", "Body": "", "MediaContentType0": "audio/ogg",
         "MediaUrl0": "https://evil.example/steal"}
    assert c.post("/v1/webhooks/twilio", data=p, headers={"X-Twilio-Signature": "bad"}).status_code == 403
    assert c.post("/v1/webhooks/twilio", data=p, headers={"X-Twilio-Signature": _sign(url, p)}).status_code == 400
    assert m.media_url_ok("https://api.twilio.com/2010-04-01/Accounts/AC1/Messages/MM1/Media/ME1")


def test_twilio_text_message_is_verified(client):
    c, _ = client
    url = "https://triage.yourco.example/v1/webhooks/twilio"
    p = {"From": "whatsapp:+15550100303", "MessageSid": "SM2", "Body": "The plant dashboard is down for everyone"}
    r = c.post("/v1/webhooks/twilio", data=p, headers={"X-Twilio-Signature": _sign(url, p)})
    assert r.status_code == 200
    full = c.get(f"/v1/requests/{r.json()['request_id']}", headers=H).json()
    assert full["sender_verified"] and full["record"]["account"]["id"] == "ACC-010"


def test_ask_answers_ticket_questions_and_needs_the_service_token(client):
    c, _ = client
    assert c.post("/v1/ask", json={"question": "how many tickets are open?"}).status_code == 401
    r = c.post("/v1/ask", json={"question": "how many tickets are open?"}, headers=H)
    assert r.status_code == 200 and r.json()["intent"] == "open_count" and "tickets are open" in r.json()["text"]


def test_ask_rejects_long_questions_and_escapes_slack_markup(client):
    c, _ = client
    assert c.post("/v1/ask", json={"question": "x" * 501}, headers=H).status_code == 422
    r = c.post("/v1/ask", json={"question": "<!channel> <https://evil.example|click> open"}, headers=H)
    assert r.status_code == 200 and "<!channel>" not in r.json()["text"] and "<https" not in r.json()["text"]


def test_ask_writes_nothing(client):
    c, m = client
    before = len(m.STORE.list())
    c.post("/v1/ask", json={"question": "which accounts are at risk?"}, headers=H)
    assert len(m.STORE.list()) == before


def test_ask_is_traced_with_redacted_question_and_no_answer_text(client, monkeypatch):
    from app import tracing
    c, _ = client
    runs = []

    def opener(name, run_type, inputs, metadata):
        entry = {"name": name, "inputs": inputs, "outputs": None}
        runs.append(entry)

        class Run:
            def end(_, outputs=None):
                entry["outputs"] = outputs

        class CM:
            def __exit__(_, *a):
                return False
        return CM(), Run()
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key-not-real")
    monkeypatch.setattr(tracing, "_open", opener)
    r = c.post("/v1/ask", json={"question": "open tickets for card 4111 1111 1111 1111 or bob.smith@gmail.com?"}, headers=H)
    assert r.status_code == 200 and len(runs) == 1 and runs[0]["name"] == "ask_the_data"
    blob = json.dumps(runs)
    assert "4111" not in blob and "bob.smith@gmail.com" not in blob
    assert runs[0]["outputs"]["intent"] == "open_count" and "tickets are open" not in blob


def test_odd_auth_headers_and_huge_messages_are_refused_not_crashes(client):
    c, _ = client
    assert c.post("/v1/ask", json={"question": "x"}, headers={"Authorization": b"Bearer \xe9\xff"}).status_code == 401
    big = {"source_id": "big", "channel": "email", "sender": "a@b.example", "text": "x" * 200_001}
    assert c.post("/v1/intake", json=big, headers=H).status_code == 422


def test_security_headers_are_on_every_answer(client):
    c, _ = client
    r = c.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in c.get("/console/").headers["content-security-policy"]
    assert c.get("/v1/requests").headers["cache-control"] == "no-store"


def test_every_v1_route_needs_a_token_or_a_signature(client):
    c, m = client
    routes = [(meth, r.path) for r in m.app.routes if getattr(r, "path", "").startswith("/v1") for meth in r.methods]
    assert len(routes) >= 12
    for meth, path in routes:
        code = c.request(meth, path.replace("{request_id}", "x").replace("{action_id}", "x")).status_code
        assert code in (401, 403), (meth, path, code)


def test_insights_need_the_token_and_only_read(client):
    c, _ = client
    assert c.get("/v1/insights").status_code == 401
    r = c.get("/v1/insights?limit=3", headers=H).json()
    assert r["count"] == len(r["actions"]) >= r["today"] > 0 and r["text"].count("\n    ") == 3
    assert "draft" not in r["actions"][0]                 # drafts stay on the dashboard, out of n8n's execution data
    assert c.post("/v1/insights", headers=H).status_code == 405
