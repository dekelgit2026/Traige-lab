"""State store: requests, actions, approvals, settings, audit log.

SQLite for local runs and tests, Postgres in production (same code, via
SQLAlchemy Core). The database, not n8n, is the source of truth for where every
message stands, so retries, timeouts, escalation and the kill switch are simple.
Schema reference: docs/specs/data-model.md and infra/sql/01_schema.sql.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import (JSON, Boolean, Column, DateTime, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, insert, select, update)

md = MetaData()

requests = Table(
    "requests", md,
    Column("id", String(64), primary_key=True),
    Column("source_key", String(200), nullable=False, unique=True),   # channel:external id -> idempotent intake
    Column("thread_key", String(200), index=True),
    Column("channel", String(20), nullable=False),
    Column("sender", String(320)),
    Column("sender_verified", Boolean, nullable=False),
    Column("account_id", String(40), index=True),
    Column("category", String(40)),
    Column("priority", String(4)),
    Column("status", String(30), nullable=False, index=True),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("approval_due_at", DateTime(timezone=True)),
    Column("claimed_by", String(40)),
    Column("claimed_at", DateTime(timezone=True)),
    Column("follow_up_of", String(64)),
    Column("record", JSON, nullable=False),                            # the pipeline output (redacted)
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

actions = Table(
    "actions", md,
    Column("id", String(40), primary_key=True),                        # idempotency key
    Column("request_id", String(64), index=True, nullable=False),
    Column("seq", Integer, nullable=False),
    Column("type", String(40), nullable=False),
    Column("risk", String(20), nullable=False),
    Column("status", String(20), nullable=False, index=True),
    Column("after_id", String(40)),
    Column("attempts", Integer, nullable=False, default=0),
    Column("lease_until", DateTime(timezone=True)),
    Column("external_id", String(200)),
    Column("error", Text),
    Column("payload", JSON, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

approvals = Table(
    "approvals", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("request_id", String(64), index=True, nullable=False),
    Column("approver", String(40), nullable=False),
    Column("outcome", String(20), nullable=False),     # approved | rejected | edited_and_approved
    Column("reason", Text),
    Column("edits", JSON),
    Column("decided_at", DateTime(timezone=True), nullable=False),
)

settings = Table(
    "settings", md,
    Column("key", String(40), primary_key=True),
    Column("value", String(200), nullable=False),
    Column("updated_by", String(40)),
    Column("updated_at", DateTime(timezone=True)),
)

audit_log = Table(   # append-only: the app role has INSERT and SELECT only in Postgres
    "audit_log", md,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("actor", String(60), nullable=False),
    Column("event", String(60), nullable=False),
    Column("request_id", String(64)),
    Column("detail", JSON),
)

pii_tokens = Table(  # in Postgres, value is pgcrypto-encrypted with a key from the secrets manager
    "pii_tokens", md,
    Column("request_id", String(64), nullable=False),
    Column("token", String(80), nullable=False),
    Column("value", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("request_id", "token"),
)

TERMINAL = {"done", "skipped", "failed", "cancelled"}
MAX_ATTEMPTS = 3
LEASE_MINUTES = 10


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Store:
    def __init__(self, url: str | None = None):
        url = url or os.getenv("DATABASE_URL", "sqlite:///./triage.db")
        self.engine = create_engine(url, future=True)
        md.create_all(self.engine)

    # ---------- settings & audit ----------
    def get_setting(self, key: str, default: str) -> str:
        with self.engine.begin() as c:
            row = c.execute(select(settings.c.value).where(settings.c.key == key)).first()
        return row[0] if row else default

    def set_setting(self, key: str, value: str, actor: str) -> None:
        with self.engine.begin() as c:
            if c.execute(select(settings.c.key).where(settings.c.key == key)).first():
                c.execute(update(settings).where(settings.c.key == key).values(value=value, updated_by=actor, updated_at=now()))
            else:
                c.execute(insert(settings).values(key=key, value=value, updated_by=actor, updated_at=now()))
            c.execute(insert(audit_log).values(at=now(), actor=actor, event=f"setting:{key}", detail={"value": value}))

    def audit(self, c, actor: str, event: str, request_id: str | None = None, detail: dict | None = None) -> None:
        c.execute(insert(audit_log).values(at=now(), actor=actor, event=event, request_id=request_id, detail=detail or {}))

    # ---------- requests ----------
    def find_by_source(self, source_key: str) -> dict | None:
        with self.engine.begin() as c:
            row = c.execute(select(requests).where(requests.c.source_key == source_key)).mappings().first()
        return dict(row) if row else None

    def open_request_in_thread(self, thread_key: str | None, days: int = 14) -> dict | None:
        """The most recent request in the same email/Slack thread, to treat a reply as a follow-up."""
        if not thread_key:
            return None
        since = now() - timedelta(days=days)
        with self.engine.begin() as c:
            row = c.execute(select(requests).where(requests.c.thread_key == thread_key, requests.c.received_at >= since)
                            .order_by(requests.c.received_at.desc())).mappings().first()
            if not row:
                return None
            refs = c.execute(select(actions.c.type, actions.c.external_id).where(
                actions.c.request_id == row["id"], actions.c.status == "done")).all()
        out = {"request_id": row["id"]}
        for t, ext in refs:
            if t == "jira.create_issue":
                out["jira_key"] = ext
            if t.startswith("salesforce.create"):
                out["sf_record_id"] = ext
        return out

    def save(self, record: dict, source_key: str, writes_enabled: bool) -> None:
        d = record["decision"]
        status = ("shadow" if not any(a["runs"] for a in d["actions"]) else
                  "pending_approval" if any(a["needs_approval"] and a["runs"] for a in d["actions"]) else "in_progress")
        received = datetime.fromisoformat(record["received_at"].replace("Z", "+00:00"))
        due = _aware(received) + timedelta(hours=d["sla"]["approval_hours"]) if status == "pending_approval" else None
        tokens = record.pop("_pii_tokens", {})
        with self.engine.begin() as c:
            c.execute(insert(requests).values(
                id=record["id"], source_key=source_key, thread_key=record.get("thread_key"), channel=record["channel"],
                sender=record.get("sender"), sender_verified=record["sender_check"]["verified"],
                account_id=(record["account"] or {}).get("id"), category=d["category"], priority=d["priority"],
                status=status, received_at=_aware(received), approval_due_at=due,
                follow_up_of=(record.get("follow_up_of") or {}).get("request_id"), record=record, updated_at=now()))
            for i, a in enumerate(d["actions"]):
                st = self._initial_status(a, writes_enabled)
                c.execute(insert(actions).values(id=a["id"], request_id=record["id"], seq=i, type=a["type"], risk=a["risk"],
                                                 status=st, after_id=a.get("after"), attempts=0, payload=a, updated_at=now()))
            for tok, val in tokens.items():
                c.execute(insert(pii_tokens).values(request_id=record["id"], token=tok, value=val,
                                                    expires_at=now() + timedelta(days=30)))
            self.audit(c, "system", "intake", record["id"], {"status": status, "category": d["category"], "priority": d["priority"]})

    @staticmethod
    def _initial_status(a: dict, writes_enabled: bool) -> str:
        if not a["runs"]:
            return "skipped"
        if a["needs_approval"]:
            return "awaiting_approval"
        if not writes_enabled and a["risk"] != "internal":
            return "held"                     # kill switch: nothing leaves until it is turned back on
        return "blocked" if a.get("after") else "ready"

    def get(self, request_id: str) -> dict | None:
        with self.engine.begin() as c:
            row = c.execute(select(requests).where(requests.c.id == request_id)).mappings().first()
            if not row:
                return None
            acts = c.execute(select(actions).where(actions.c.request_id == request_id).order_by(actions.c.seq)).mappings().all()
            appr = c.execute(select(approvals).where(approvals.c.request_id == request_id)).mappings().all()
        return {**dict(row), "actions": [dict(a) for a in acts], "approvals": [dict(a) for a in appr]}

    def list(self, status: str | None = None, limit: int = 200) -> list[dict]:
        q = select(requests).order_by(requests.c.approval_due_at.is_(None), requests.c.approval_due_at, requests.c.received_at.desc()).limit(limit)
        if status:
            q = q.where(requests.c.status == status)
        with self.engine.begin() as c:
            return [dict(r) for r in c.execute(q).mappings().all()]

    def claim(self, request_id: str, user: str) -> bool:
        with self.engine.begin() as c:
            row = c.execute(select(requests.c.claimed_by, requests.c.claimed_at).where(requests.c.id == request_id)).first()
            if row and row[0] and row[0] != user and _aware(row[1]) > now() - timedelta(minutes=15):
                return False
            c.execute(update(requests).where(requests.c.id == request_id).values(claimed_by=user, claimed_at=now()))
            self.audit(c, user, "claim", request_id)
        return True

    # ---------- approvals ----------
    def decide(self, request_id: str, approver: str, outcome: str, reason: str | None, edits: dict | None,
               new_actions: list[dict] | None, writes_enabled: bool) -> dict:
        """Record the approval BEFORE releasing anything."""
        with self.engine.begin() as c:
            req = c.execute(select(requests).where(requests.c.id == request_id)).mappings().first()
            if not req:
                raise KeyError(request_id)
            if req["status"] != "pending_approval":
                return {"changed": False, "status": req["status"]}       # double click / second approver: no-op
            c.execute(insert(approvals).values(request_id=request_id, approver=approver, outcome=outcome, reason=reason,
                                               edits=edits or None, decided_at=now()))
            if outcome == "rejected":
                c.execute(update(actions).where(actions.c.request_id == request_id, actions.c.status == "awaiting_approval")
                          .values(status="cancelled", updated_at=now()))
                c.execute(update(requests).where(requests.c.id == request_id).values(status="rejected", updated_at=now()))
            else:
                if new_actions is not None:     # edits re-planned the request: replace pending actions
                    c.execute(update(actions).where(actions.c.request_id == request_id, actions.c.status == "awaiting_approval")
                              .values(status="cancelled", updated_at=now()))
                    existing = {r[0] for r in c.execute(select(actions.c.id).where(actions.c.request_id == request_id)).all()}
                    for i, a in enumerate(new_actions):
                        if a["id"] in existing:
                            continue
                        a = {**a, "needs_approval": False}
                        c.execute(insert(actions).values(id=a["id"], request_id=request_id, seq=100 + i, type=a["type"],
                                                         risk=a["risk"], status=self._initial_status(a, writes_enabled),
                                                         after_id=a.get("after"), attempts=0, payload=a, updated_at=now()))
                else:
                    target = "ready" if writes_enabled else "held"
                    c.execute(update(actions).where(actions.c.request_id == request_id, actions.c.status == "awaiting_approval",
                                                    actions.c.after_id.is_(None)).values(status=target, updated_at=now()))
                    c.execute(update(actions).where(actions.c.request_id == request_id, actions.c.status == "awaiting_approval")
                              .values(status="blocked", updated_at=now()))
                vals = {"status": "in_progress", "updated_at": now()}
                if edits and edits.get("priority"):
                    vals["priority"] = edits["priority"]
                if edits and edits.get("category"):
                    vals["category"] = edits["category"]
                c.execute(update(requests).where(requests.c.id == request_id).values(**vals))
            self.audit(c, approver, f"decision:{outcome}", request_id, {"reason": reason, "edits": edits})
        return {"changed": True, "status": "rejected" if outcome == "rejected" else "in_progress"}

    # ---------- action execution (n8n is the worker) ----------
    def lease_ready(self, limit: int = 20, worker: str = "n8n") -> list[dict]:
        t = now()
        with self.engine.begin() as c:
            c.execute(update(actions).where(actions.c.status == "running", actions.c.lease_until < t)
                      .values(status="ready", updated_at=t))                       # expired leases come back
            rows = c.execute(select(actions).where(actions.c.status == "ready").order_by(actions.c.updated_at).limit(limit)).mappings().all()
            out = []
            for r in rows:
                res = c.execute(update(actions).where(actions.c.id == r["id"], actions.c.status == "ready")
                                .values(status="running", lease_until=t + timedelta(minutes=LEASE_MINUTES),
                                        attempts=r["attempts"] + 1, updated_at=t))
                if res.rowcount:
                    req = c.execute(select(requests.c.record).where(requests.c.id == r["request_id"])).first()
                    dep = c.execute(select(actions.c.external_id).where(actions.c.id == r["after_id"])).first() if r["after_id"] else None
                    out.append({**dict(r), "attempts": r["attempts"] + 1, "request": req[0] if req else None,
                                "depends_on_external_id": dep[0] if dep else None})
        return out

    def report(self, action_id: str, status: str, external_id: str | None = None, error: str | None = None) -> dict:
        with self.engine.begin() as c:
            a = c.execute(select(actions).where(actions.c.id == action_id)).mappings().first()
            if not a:
                raise KeyError(action_id)
            if a["status"] in TERMINAL:
                return {"status": a["status"], "duplicate_report": True}
            if status == "done":
                new = "done"
            elif a["attempts"] < MAX_ATTEMPTS:
                new = "ready"
            else:
                new = "failed"
            c.execute(update(actions).where(actions.c.id == action_id).values(
                status=new, external_id=external_id or a["external_id"], error=error, lease_until=None, updated_at=now()))
            if new == "done":
                c.execute(update(actions).where(actions.c.after_id == action_id, actions.c.status == "blocked")
                          .values(status="ready", updated_at=now()))
            if new == "failed":   # dependents can't run either; surface for a person
                c.execute(update(actions).where(actions.c.after_id == action_id, actions.c.status == "blocked")
                          .values(status="cancelled", error="dependency failed", updated_at=now()))
            open_left = c.execute(select(actions.c.id).where(actions.c.request_id == a["request_id"],
                                                             actions.c.status.not_in(list(TERMINAL)))).first()
            failed_any = c.execute(select(actions.c.id).where(actions.c.request_id == a["request_id"],
                                                              actions.c.status == "failed")).first()
            if not open_left:
                c.execute(update(requests).where(requests.c.id == a["request_id"])
                          .values(status="needs_attention" if failed_any else "done", updated_at=now()))
            self.audit(c, "n8n", f"action:{new}", a["request_id"], {"action": action_id, "type": a["type"], "error": error})
        return {"status": new}

    def release_held(self, actor: str) -> int:
        with self.engine.begin() as c:
            n = c.execute(update(actions).where(actions.c.status == "held", actions.c.after_id.is_(None))
                          .values(status="ready", updated_at=now())).rowcount
            n += c.execute(update(actions).where(actions.c.status == "held").values(status="blocked", updated_at=now())).rowcount
            self.audit(c, actor, "release_held", None, {"count": n})
        return n

    # ---------- escalation ----------
    def escalations(self) -> list[dict]:
        t = now()
        out = []
        with self.engine.begin() as c:
            for r in c.execute(select(requests).where(requests.c.status == "pending_approval")).mappings():
                due = _aware(r["approval_due_at"])
                if due and due <= t:
                    late = (t - due).total_seconds() / 60
                    level = "page_approver" if r["priority"] == "P1" and late >= 15 else "remind_channel"
                    out.append({"kind": "approval_overdue", "request_id": r["id"], "priority": r["priority"],
                                "minutes_overdue": round(late), "level": level})
            for a in c.execute(select(actions).where(actions.c.status == "failed")).mappings():
                out.append({"kind": "action_failed", "request_id": a["request_id"], "action_id": a["id"],
                            "type": a["type"], "error": a["error"], "level": "remind_channel"})
        return out
