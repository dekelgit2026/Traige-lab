"""Triage for one inbound message:
verify sender -> resolve account -> guardrails -> classify -> policy -> record.
Pure function of its inputs: no database, no network except the model call."""
from __future__ import annotations

import json
import os
import random
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import guardrails, tracing
from .policy import decide, load_policy
from .providers import Provider, get_provider

DATA = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parents[3] / "data"))
_rng = random.SystemRandom()          # audit sampling must be random per message, never seeded
INTERNAL_DOMAINS = {d.strip().lower() for d in os.getenv("INTERNAL_DOMAINS", "yourco.example").split(",") if d.strip()}


class AccountDirectory:
    """Account facts. Local: data/accounts.json. Production: a nightly copy of
    Salesforce Account fields in Postgres (docs/specs/data-model.md)."""

    def __init__(self, path: Path | None = None):
        path = path or Path(os.getenv("ACCOUNTS_FILE") or DATA / "accounts.json")
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.accounts = {a["id"]: a for a in raw["accounts"]}
        self.by_domain: dict[str, dict] = {}
        self.by_channel: dict[str, dict] = {}
        for a in raw["accounts"]:
            for key, idx in ((a["domain"], self.by_domain), (a.get("slack_channel"), self.by_channel)):
                if key and key in idx:
                    raise ValueError(f"Two accounts share {key!r}: {idx[key]['id']} and {a['id']}. Fix the CRM data.")
                if key:
                    idx[key] = a
        self.by_phone = {c["phone"]: self.accounts[c["account_id"]] for c in raw.get("whatsapp_contacts", [])}

    def resolve(self, channel: str, sender: str, slack_channel: str | None = None,
                sender_email: str | None = None) -> tuple[dict | None, str]:
        """Returns (account, how). For Slack, the poster's profile email wins over the channel."""
        if channel == "whatsapp":
            return self.by_phone.get(re.sub(r"[^\d+]", "", sender)), "phone"
        addr = sender_email if channel == "slack" else sender
        m = re.search(r"@([\w.\-]+)$", (addr or "").strip().lower())
        if m and m.group(1) in self.by_domain:
            return self.by_domain[m.group(1)], "email_domain"
        if channel == "slack" and slack_channel in self.by_channel:
            return self.by_channel[slack_channel], "slack_channel"
        return None, "none"


def sender_verified(message: dict, account_how: str) -> tuple[bool, str]:
    """Is the sender who they claim to be? (docs/specs/guardrails-and-hitl.md)"""
    ch = message.get("channel")
    if ch == "email":
        ar = (message.get("auth_results") or "").lower()
        if "dmarc=pass" in ar:
            return True, "dmarc_pass"
        return False, "no_dmarc_pass"
    if ch == "slack":
        email = (message.get("sender_email") or "").lower()
        domain = email.rsplit("@", 1)[-1] if "@" in email else ""
        if domain in INTERNAL_DOMAINS:
            return False, "internal_poster"           # staff relaying a customer: a person must confirm
        if account_how == "email_domain":
            return True, "slack_profile_email"
        return False, "slack_unmapped_user"
    if ch == "whatsapp":
        return bool(message.get("signature_verified")), "twilio_signature" if message.get("signature_verified") else "unsigned"
    return False, "unknown_channel"


def run(message: dict, provider: Provider | None = None, *args, **kwargs) -> dict:
    """Traced wrapper (tracing.py): a trace holds ids, labels and counts only, never the raw message."""
    provider = provider or get_provider()
    with tracing.span("triage_request", inputs={"channel": message.get("channel", "email"), "source_id": message.get("source_id")},
                      metadata={"provider": getattr(provider, "name", "?"), "model": getattr(provider, "model", "?"),
                                "mode": "mock" if getattr(provider, "name", "") == "mock" else "live"}) as root:
        out = _run(message, provider, *args, **kwargs)
        d = out["decision"]
        root.set(category=d["category"], priority=d["priority"], requires_approval=d["requires_approval"],
                 phase=d["phase"], actions=len(d["actions"]), sender_verified=out["sender_check"]["verified"],
                 account_matched=bool(out["account"]), tokens_in=out["model"].get("tokens_in"),
                 tokens_out=out["model"].get("tokens_out"), cost_usd=out["model"].get("cost_usd"))
        return out


def _run(message: dict, provider: Provider, directory: AccountDirectory | None = None,
         policy: dict | None = None, phase: str | None = None, follow_up_of: dict | None = None,
         sample_draw: float | None = None) -> dict:
    directory = directory or AccountDirectory()
    policy = policy or load_policy()
    phase = phase or os.getenv("ACTIVE_PHASE", "gated")

    channel = message.get("channel", "email")
    sender = message.get("sender", "")
    text = (message.get("subject", "") + "\n" + message.get("text", "")).strip()
    msg_id = message.get("id") or f"msg_{_rng.getrandbits(48):012x}"

    with tracing.span("resolve_account") as sp:
        account, how = directory.resolve(channel, sender, message.get("slack_channel"), message.get("sender_email"))
        verified, why = sender_verified(message, how)
        sp.set(account_id=account["id"] if account else None, matched_by=how, sender_verified=verified, reason=why)
    allow = {a for a in (sender, message.get("sender_email")) if a and "@" in a}
    with tracing.span("guardrails") as sp:
        scan = guardrails.scan(text, allow_emails=allow)
        sp.set(pii_found=scan.pii_found, injection_suspected=scan.injection_suspected)

    ctx = {"account_name": account["name"] if account else None, "channel": channel, "is_follow_up": bool(follow_up_of)}
    # Triage may read the sender's own address; a trace may not, even when it is typed in the message (a signature).
    for_trace = guardrails.redact(scan.redacted_text).redacted_text
    with tracing.span("classify", run_type="llm", inputs={"redacted_text": for_trace, "channel": channel},
                      metadata={"ls_model_name": str(getattr(provider, "model", "?")).split("/")[-1],
                                "ls_provider": str(getattr(provider, "model", "?")).split("/")[0]}) as sp:
        verdict = provider.classify(scan.redacted_text, ctx)
        meta = verdict.pop("_meta", {})
        sp.set(category=verdict.get("category"), confidence=verdict.get("confidence"),
               tokens_in=meta.get("tokens_in"), tokens_out=meta.get("tokens_out"), cost_usd=meta.get("cost_usd"),
               latency_ms=meta.get("latency_ms"))
        if meta.get("tokens_in") is not None:          # LangSmith turns this into tokens and cost on the span
            sp.set(usage_metadata={"input_tokens": meta["tokens_in"], "output_tokens": meta.get("tokens_out") or 0,
                                   "total_tokens": meta["tokens_in"] + (meta.get("tokens_out") or 0)})
    verdict["_meta"] = {k: v for k, v in meta.items() if k == "disagreement"}
    with tracing.span("decide") as sp:
        decision = decide(verdict, account, {"pii_detected": scan.pii_detected, "pii_found": scan.pii_found,
                                             "injection_suspected": scan.injection_suspected},
                          policy, phase, message_id=msg_id, sender_verified=verified, follow_up_of=follow_up_of,
                          sample_draw=_rng.random() if sample_draw is None else sample_draw)
        sp.set(priority=decision.priority, severity_priority=decision.severity_priority,
               override_reasons=decision.override_reasons, requires_approval=decision.requires_approval,
               approval_reasons=decision.approval_reasons)
    verdict.pop("_meta", None)
    return {
        "id": msg_id,
        "received_at": message.get("received_at") or datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "sender": sender,
        "thread_key": message.get("thread_key"),
        "account": {k: account.get(k) for k in ("id", "sf_id", "name", "tier", "vip", "icp", "arr_usd", "csm",
                                                 "supervisor", "renewal_date")} if account else None,
        "sender_check": {"verified": verified, "how": why, "account_matched_by": how},
        "redacted_text": scan.redacted_text,
        "guardrails": {"pii_found": scan.pii_found, "injection_suspected": scan.injection_suspected,
                       "injection_hits": scan.injection_hits},
        "verdict": verdict,
        "model": meta,
        "decision": asdict(decision),
        "_pii_tokens": scan.tokens,   # goes to the pii_tokens table only; never to logs, Slack or n8n history
    }
