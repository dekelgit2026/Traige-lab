"""triage-service HTTP API.

n8n (the worker) calls:
  POST /v1/intake                      normalized message in -> decision + actions (idempotent)
  POST /v1/requests/{id}/decision      approver's choice from Slack or the console
  POST /v1/actions/lease               take ready actions to execute
  POST /v1/actions/{id}/result         report done / failed for one action
  GET  /v1/escalations                 overdue approvals, failed actions (every 5 min)
  GET  /v1/insights                    ranked actions a person should take next (read-only)
  POST /v1/ask                         plain-language question about the tickets -> counted answer (read-only)
  POST /v1/workflow-errors             a failed n8n workflow -> a red trace in LangSmith
Console calls:
  GET  /v1/requests, GET /v1/requests/{id}, POST /v1/requests/{id}/claim
Admin (separate token, audited):
  GET/PUT /v1/admin/settings  (phase, writes_enabled = kill switch), POST /v1/admin/release-held
Twilio calls:
  POST /v1/webhooks/twilio             WhatsApp voice notes (signature verified here, not in n8n)

The service never writes to Salesforce, Jira or Slack itself; n8n does, using
the action list and idempotency keys from here.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import os
from dataclasses import asdict
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from . import address_check, tracing
from .ask_router import make_router
from .guardrails import scan, slack_safe
from .pipeline import AccountDirectory, run
from .policy import decide, load_policy, tier_matches
from .providers import CATEGORIES, get_provider
from .store import Store

app = FastAPI(title="triage-service", version="1.0.0")
CONSOLE_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
               "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/console"):   # injected markup could not send data anywhere
        r.headers["Content-Security-Policy"] = CONSOLE_CSP
        r.headers["Cache-Control"] = "no-cache"   # always the newest build of the dashboard
    elif request.url.path.startswith("/v1"):
        r.headers["Cache-Control"] = "no-store"
    return r


@app.middleware("http")
async def trace_failures(request: Request, call_next):
    """Every failed API call becomes a red trace: a wrong token, a refused approval, a crash. Route and status only."""
    def failed(why: str) -> None:
        route = getattr(request.scope.get("route"), "path", "unknown")
        tracing.event("request_failed", {"method": request.method, "route": route}, error=why)
    api = request.url.path.startswith("/v1")
    try:
        r = await call_next(request)
    except Exception as exc:
        if api:
            failed(f"HTTP 500 ({type(exc).__name__})")
        raise
    if api and r.status_code >= 400:
        failed(f"HTTP {r.status_code}")
    return r


_GUI = os.getenv("CONSOLE_DIR")
if _GUI and os.path.isdir(_GUI):   # the approver console (static); in production put it behind SSO
    from fastapi.staticfiles import StaticFiles
    app.mount("/console", StaticFiles(directory=_GUI, html=True), name="console")
POLICY, DIRECTORY = load_policy(), AccountDirectory()
ASK_ROUTER = make_router()               # None unless ASK_ROUTER=model and a provider is configured


def attach_account_health(directory: AccountDirectory, policy: dict) -> int:
    """Adds each account's churn level from the unified ticket history (ticketsrc), if available.
    Missing data or package: the service runs without it and says so in /healthz."""
    if not (policy.get("account_health") or {}).get("enabled"):
        return 0
    try:
        from ticketsrc import Directory, health_snapshot, load_all
        d = Directory.load()
        snap = health_snapshot(d.accounts, load_all(d))
    except (ImportError, FileNotFoundError, KeyError, ValueError):
        return 0
    for aid, h in snap.items():
        if aid in directory.accounts:
            directory.accounts[aid]["health"] = h
    return len(snap)


HEALTH_ACCOUNTS = attach_account_health(DIRECTORY, POLICY)
STORE = Store()
address_check.start()


def _env_set(name: str) -> set[str]:
    return {x.strip() for x in os.getenv(name, "").split(",") if x.strip()}


def _bearer(expected_env: str):
    def check(authorization: str = Header(default="")):
        expected = os.getenv(expected_env, "")
        if not expected or not hmac.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "unauthorized")
    return check


service_auth = _bearer("TRIAGE_SERVICE_TOKEN")
admin_auth = _bearer("TRIAGE_ADMIN_TOKEN")


def phase() -> str:
    return STORE.get_setting("phase", os.getenv("ACTIVE_PHASE", "shadow"))


def writes_enabled() -> bool:
    return STORE.get_setting("writes_enabled", "true") == "true"


class Inbound(BaseModel):
    source_id: str = Field(description="Gmail message id, Slack channel+ts, Twilio MessageSid", max_length=1000)
    channel: str                          # email | slack | whatsapp
    sender: str = Field(max_length=1000)
    sender_email: str | None = None       # Slack: poster's profile email (users:read.email)
    subject: str = Field(default="", max_length=5000)
    text: str = Field(max_length=200_000)  # far above a real email; stops one message from tying up the service
    thread_key: str | None = None         # Gmail threadId, Slack thread_ts, WhatsApp phone
    slack_channel: str | None = None
    auth_results: str | None = None       # email Authentication-Results header (DMARC)
    received_at: str | None = None
    signature_verified: bool = False      # set only by this service's own Twilio webhook


@app.get("/healthz")
def healthz():
    return {"ok": True, "phase": phase(), "writes_enabled": writes_enabled(),
            "provider": os.getenv("PRIMARY_PROVIDER", "mock"), "account_health_loaded": HEALTH_ACCOUNTS}


def intake_message(msg: dict) -> dict:
    source_key = f"{msg['channel']}:{msg['source_id']}"
    existing = STORE.find_by_source(source_key)
    if existing:                                   # Gmail at-least-once, Slack retries: same answer, no new work
        tracing.event("duplicate_message", {"channel": msg["channel"]}, {"request_id": existing["id"]})
        return {"duplicate": True, **STORE.get(existing["id"])}
    follow = STORE.open_request_in_thread(msg.get("thread_key"))
    msg = {**msg, "id": f"req_{hashlib.sha256(source_key.encode()).hexdigest()[:16]}"}
    try:
        rec = run(msg, get_provider(), DIRECTORY, POLICY, phase(), follow_up_of=follow)
    except Exception as exc:   # model or gateway down: never fall back to the keyword model in production
        raise HTTPException(503, f"classification unavailable: {type(exc).__name__}; n8n will retry") from exc
    rec["follow_up_of"] = follow
    rec["source_id"] = msg["source_id"]              # Gmail message id / Slack channel:ts, for the acknowledgement
    STORE.save(rec, source_key, writes_enabled())
    return {"duplicate": False, **STORE.get(rec["id"])}


@app.post("/v1/intake", dependencies=[Depends(service_auth)])
def intake(msg: Inbound):
    m = msg.model_dump()
    m["signature_verified"] = False        # callers cannot claim a verified signature
    return intake_message(m)


class DecisionIn(BaseModel):
    approver: str                          # Slack user id captured by the approval button
    outcome: str                           # approved | rejected
    reason: str | None = None
    edits: dict | None = None              # {category?, priority?, owner?}


@app.post("/v1/requests/{request_id}/decision", dependencies=[Depends(service_auth)])
def decision(request_id: str, d: DecisionIn):
    if d.approver not in _env_set("APPROVER_SLACK_IDS"):
        raise HTTPException(403, "this person is not on the approver list")
    if d.outcome not in ("approved", "rejected"):
        raise HTTPException(422, "outcome must be approved or rejected")
    if (d.edits or d.outcome == "rejected") and not (d.reason or "").strip():
        raise HTTPException(422, "a reason is required when rejecting or changing the AI's call")
    req = STORE.get(request_id)
    if not req:
        raise HTTPException(404, "no such request")
    new_actions = None
    if d.edits and d.outcome == "approved":
        new_actions = replan(req, d.edits)
    outcome = "edited_and_approved" if d.edits and d.outcome == "approved" else d.outcome
    with tracing.span("approval_decision", inputs={"request_id": request_id, "outcome": outcome, "edited": sorted(d.edits or {})}) as rec:
        done = STORE.decide(request_id, d.approver, outcome, d.reason, d.edits, new_actions, writes_enabled())
        rec.set(recorded=True)                             # not who, and not their free-text reason
    return done


def replan(req: dict, edits: dict) -> list[dict]:
    rec = req["record"]
    verdict = copy.deepcopy(rec["verdict"])
    if edits.get("category"):
        if edits["category"] not in CATEGORIES:
            raise HTTPException(422, "unknown category")
        verdict["category"] = edits["category"]
        verdict["secondary_categories"] = [s for s in verdict.get("secondary_categories", []) if s != edits["category"]]
    if edits.get("priority"):
        verdict["suggested_priority"] = edits["priority"]
    account = DIRECTORY.accounts.get((rec.get("account") or {}).get("id"))
    if account and edits.get("owner"):
        account = {**account, "csm": edits["owner"], "csm_slack": None}
    pol = copy.deepcopy(POLICY)
    if edits.get("priority"):
        pol["priority_override"]["mode"] = "off"          # a person's explicit priority wins
    dec = decide(verdict, account, {}, pol, phase(), message_id=req["id"] + "|edit",
                 sender_verified=rec["sender_check"]["verified"])
    acts = [a for a in dec.actions if a["risk"] != "customer_ack"]
    if edits.get("priority"):
        for a in acts:
            if a["type"] == "jira.create_issue":
                a["priority"] = edits["priority"]
    return acts


@app.post("/v1/actions/lease", dependencies=[Depends(service_auth)])
def lease(limit: int = 20):
    ready = STORE.lease_ready(limit)
    if ready:                                              # n8n asks every minute; an empty answer is not worth a trace
        tracing.event("actions_leased", {"limit": limit}, {"count": len(ready)})
    return ready


class ResultIn(BaseModel):
    status: str                           # done | failed
    external_id: str | None = None        # Jira key, Salesforce id, Slack ts
    error: str | None = None


@app.post("/v1/actions/{action_id}/result", dependencies=[Depends(service_auth)])
def result(action_id: str, r: ResultIn):
    try:
        done = STORE.report(action_id, r.status, r.external_id, r.error)
    except KeyError:
        raise HTTPException(404, "no such action")
    tracing.event("action_result", {"action_id": action_id}, {"status": r.status},
                  error=scan(r.error or "failed").redacted_text[:300] if r.status == "failed" else None)
    return done


class WorkflowErrorIn(BaseModel):
    workflow: str = Field(max_length=200)
    node: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=5000)


@app.post("/v1/workflow-errors", dependencies=[Depends(service_auth)])
def workflow_error(e: WorkflowErrorIn):
    """n8n's error handler calls this, so a failure outside this service shows up next to everything else."""
    tracing.event("n8n_workflow_failed", {"workflow": e.workflow, "node": e.node},
                  error=scan(e.message or "no message").redacted_text[:300])
    return {"recorded": tracing.enabled()}


class AskIn(BaseModel):
    question: str = Field(max_length=500)


@app.post("/v1/ask", dependencies=[Depends(service_auth)])
def ask(q: AskIn):
    """Read-only: counts come from the unified tickets (and the live feed, if one is running), never from a model.
    Ticket-derived text in the answer is escaped before it can reach Slack."""
    try:
        from ticketsrc import Directory, adapters, load_all
        from ticketsrc import ask as ticket_ask
    except ImportError:
        raise HTTPException(503, "ticket data is not available in this build")
    d = Directory.load()
    redacted = scan(q.question).redacted_text              # a question can contain anything a person typed
    with tracing.span("ask_the_data", inputs={"question": redacted}, metadata={"router": "model" if ASK_ROUTER else "keywords"}) as rec:
        r = ticket_ask(q.question, load_all(d), d.accounts, adapters.default_as_of(), adapters.releases(),
                       sla=POLICY["sla_hours"], is_top=lambda a: bool(tier_matches(a, POLICY)), router=ASK_ROUTER)
        rec.set(intent=r["intent"], data=r.get("data", {}), answer_chars=len(r["text"]))   # counts and ids, not the text
    # Titles are typed by customers, so an answer that shows one is redacted like any other customer text.
    return {"intent": r["intent"], "text": slack_safe(scan(r["text"]).redacted_text, 3000)}


@app.get("/v1/insights", dependencies=[Depends(service_auth)])
def insights(limit: int = 5):
    """Read-only: the ranked action queue, for the daily Slack brief. Rules find the actions, a person carries them out."""
    try:
        from ticketsrc import Directory, action_queue, adapters, digest_text, load_all
    except ImportError:
        raise HTTPException(503, "ticket data is not available in this build")
    d, now = Directory.load(), adapters.default_as_of()
    with tracing.span("action_queue", inputs={"limit": limit}) as rec:
        queue = action_queue(load_all(d), d.accounts, now, POLICY["sla_hours"], lambda a: bool(tier_matches(a, POLICY)))
        rec.set(count=len(queue), actions=[a["id"] for a in queue])
    clean = lambda s: scan(s).redacted_text                                        # noqa: E731  ticket titles are customer text
    keep = ("id", "agent", "due", "owner", "accounts", "tickets", "arr_usd", "score")
    return {"count": len(queue), "today": sum(a["due"] == "today" for a in queue),
            "text": slack_safe(clean(digest_text(queue, now, max(1, min(limit, 20)))), 3000),
            "actions": [{**{k: a[k] for k in keep}, "title": clean(a["title"]), "why": [clean(w) for w in a["why"]], "step": clean(a["step"])} for a in queue]}


@app.get("/v1/escalations", dependencies=[Depends(service_auth)])
def escalations():
    return STORE.escalations()


@app.get("/v1/requests", dependencies=[Depends(service_auth)])
def list_requests(status: str | None = None):
    return STORE.list(status)


@app.get("/v1/requests/{request_id}", dependencies=[Depends(service_auth)])
def get_request(request_id: str):
    r = STORE.get(request_id)
    if not r:
        raise HTTPException(404)
    return r


@app.post("/v1/requests/{request_id}/claim", dependencies=[Depends(service_auth)])
def claim(request_id: str, user: str):
    if not STORE.claim(request_id, user):
        raise HTTPException(409, "someone else is working on this")
    tracing.event("request_claimed", {"request_id": request_id})
    return {"claimed_by": user}


class SettingsIn(BaseModel):
    actor: str
    phase: str | None = None
    writes_enabled: bool | None = None
    confirm: str = ""                     # must equal the new phase name or "stop writes" / "resume writes"


@app.get("/v1/admin/settings", dependencies=[Depends(admin_auth)])
def get_settings():
    return {"phase": phase(), "writes_enabled": writes_enabled()}


@app.put("/v1/admin/settings", dependencies=[Depends(admin_auth)])
def put_settings(s: SettingsIn):
    if s.phase:
        if s.phase not in POLICY["phases"]:
            raise HTTPException(422, "unknown phase")
        if s.confirm != s.phase:
            raise HTTPException(422, "type the phase name to confirm")
        STORE.set_setting("phase", s.phase, s.actor)
    if s.writes_enabled is not None:
        word = "resume writes" if s.writes_enabled else "stop writes"
        if s.confirm != word:
            raise HTTPException(422, f"type '{word}' to confirm")
        STORE.set_setting("writes_enabled", "true" if s.writes_enabled else "false", s.actor)
    tracing.event("settings_changed", {"phase": s.phase, "writes_enabled": s.writes_enabled})
    return get_settings()


@app.post("/v1/admin/release-held", dependencies=[Depends(admin_auth)])
def release_held(actor: str):
    if not writes_enabled():
        raise HTTPException(409, "writes are stopped; resume them first")
    return {"released": STORE.release_held(actor)}


# ---------------------------------------------------------------------------
# WhatsApp (Twilio) voice notes. Verified here because it is security code.
# ---------------------------------------------------------------------------
TWILIO_MEDIA_HOSTS = {"api.twilio.com"}


def twilio_signature_ok(url: str, params: dict, signature: str, auth_token: str) -> bool:
    """Twilio's documented scheme: HMAC-SHA1 over the full URL + sorted POST params, base64."""
    if not auth_token:                     # not configured: an empty key would let anyone compute a valid signature
        return False
    data = url + "".join(k + params[k] for k in sorted(params))
    expected = base64.b64encode(hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(expected.encode(), (signature or "").encode())


def media_url_ok(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" and u.hostname in TWILIO_MEDIA_HOSTS and u.path.startswith("/2010-04-01/Accounts/")


@app.post("/v1/webhooks/twilio")
async def twilio_webhook(request: Request, x_twilio_signature: str = Header(default="")):
    form = {k: str(v) for k, v in (await request.form()).items()}
    public_url = os.getenv("TWILIO_WEBHOOK_PUBLIC_URL", str(request.url))
    if not twilio_signature_ok(public_url, form, x_twilio_signature, os.getenv("TWILIO_AUTH_TOKEN", "")):
        raise HTTPException(403, "bad signature")
    text = form.get("Body", "")
    if form.get("MediaContentType0", "").startswith("audio/"):
        media = form.get("MediaUrl0", "")
        if not media_url_ok(media):
            raise HTTPException(400, "media must come from Twilio")
        text = "[voice note transcript] " + transcribe(media)
    if not text.strip():
        return {"ignored": "empty message"}
    sender = form.get("From", "").replace("whatsapp:", "")
    out = intake_message({"source_id": form.get("MessageSid", ""), "channel": "whatsapp", "sender": sender,
                          "text": text, "thread_key": f"wa:{sender}", "signature_verified": True})
    notify_n8n(out["id"])
    return {"request_id": out["id"]}


def transcribe(media_url: str) -> str:  # pragma: no cover - network
    import httpx
    from openai import OpenAI
    audio = httpx.get(media_url, auth=(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]),
                      timeout=20, follow_redirects=True)   # Twilio redirects to its own media CDN
    audio.raise_for_status()
    client = OpenAI(base_url=os.environ["LITELLM_BASE_URL"], api_key=os.environ["LITELLM_VIRTUAL_KEY"])
    r = client.audio.transcriptions.create(model=os.getenv("STT_MODEL", "openai/gpt-live-transcribe"),
                                           file=("note.ogg", audio.content))
    return r.text   # audio bytes are not stored anywhere


def notify_n8n(request_id: str) -> None:  # pragma: no cover - network
    url = os.getenv("N8N_APPROVAL_WEBHOOK_URL")
    if url:
        import httpx
        httpx.post(url, json={"request_id": request_id},
                   headers={"Authorization": f"Bearer {os.getenv('N8N_WEBHOOK_TOKEN', '')}"}, timeout=10)
