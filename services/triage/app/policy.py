"""Deterministic policy engine.

Input: the model's verdict, CRM facts about the account, guardrail results and
sender verification. Output: final priority, the full list of actions (each
with a risk class and an idempotency key), and which of them need a human.
The model cannot change any of this; it only supplies the verdict.
"""
from __future__ import annotations

import copy
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

POLICY_PATH = Path(os.getenv("POLICY_PATH", Path(__file__).resolve().parents[3] / "config" / "policy.yaml"))
PRIO = ["P1", "P2", "P3", "P4"]


def load_policy(path: Path | str = POLICY_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class Decision:
    category: str
    priority: str | None                  # final priority
    severity_priority: str | None         # what the model's severity alone gives
    override_reasons: list[str]
    actions: list[dict]
    approval_reasons: list[str]           # why external writes need a human (empty = none needed)
    requires_approval: bool
    phase: str
    post_review: bool = False             # auto-approved, but sampled for review afterwards
    page: bool = False
    sla: dict = field(default_factory=dict)


def tier_matches(account: dict | None, policy: dict) -> list[dict]:
    if not account:
        return []
    out = []
    for rule in policy["priority_override"]["rules"]:
        v = account.get(rule["field"])
        if ("equals" in rule and v == rule["equals"]) or ("gte" in rule and v is not None and v >= rule["gte"]):
            out.append(rule)
    return out


def override_reasons(account: dict | None, policy: dict) -> list[str]:
    return [r["name"] for r in tier_matches(account, policy)]


def final_priority(sev_p: str, account: dict | None, policy: dict, sender_verified: bool) -> tuple[str, list[str]]:
    cfg = policy["priority_override"]
    rules = tier_matches(account, policy)
    if not rules or cfg["mode"] == "off" or (cfg.get("only_for_verified_senders") and not sender_verified):
        return sev_p, []
    names = [r["name"] for r in rules]
    if cfg["mode"] == "force_p1":
        return "P1", names
    floor = min((r["floor"] for r in rules), key=PRIO.index)          # floor mode: strongest floor wins
    final = min(sev_p, floor, key=PRIO.index)
    return final, (names if final != sev_p else [])


def _key(message_id: str, kind: str, n: int) -> str:
    return hashlib.sha256(f"{message_id}|{kind}|{n}".encode()).hexdigest()[:20]


def _owner(account: dict | None, who: str) -> dict:
    if not account:
        return {"name": "Triage queue", "slack": None, "sf_user_id": None, "fallback": True}
    if who == "csm" and account.get("csm"):
        return {"name": account["csm"], "slack": account.get("csm_slack"), "sf_user_id": account.get("csm_sf_user_id"),
                "fallback": False}
    return {"name": account.get("supervisor"), "slack": account.get("supervisor_slack"),
            "sf_user_id": account.get("supervisor_sf_user_id"), "fallback": who == "csm"}


def plan_actions(cat: str, account: dict | None, priority: str | None, verdict: dict, policy: dict,
                 follow_up_of: dict | None = None) -> list[dict]:
    """Every action the system would take, in order. Nothing is dropped:
    categories with no system get a human_review action."""
    acc = account or {}
    r = policy["routing"].get(cat, {"system": "none"})
    acts: list[dict] = []
    if follow_up_of:   # a reply on an open request: add to the existing record, don't create a new one
        if follow_up_of.get("jira_key"):
            acts.append({"type": "jira.add_comment", "issue_key": follow_up_of["jira_key"]})
        if follow_up_of.get("sf_record_id"):
            acts.append({"type": "salesforce.add_note", "record_id": follow_up_of["sf_record_id"]})
        if acts:
            return acts
    if cat in ("renewal", "cancellation_risk", "legal"):
        owner = _owner(account, r.get("owner", "csm"))
        subject = {"renewal": "Renewal request", "cancellation_risk": "Churn risk", "legal": "Legal request"}[cat]
        acts.append({"type": "salesforce.create_task", "account_sf_id": acc.get("sf_id"),
                     "what": "renewal_opportunity" if cat == "renewal" else "account",
                     "owner": owner["name"], "owner_slack": owner["slack"], "owner_sf_user_id": owner["sf_user_id"],
                     "owner_is_fallback": owner["fallback"],
                     "subject": f"{subject}: {acc.get('name', 'unknown account')}", "due_in_days": 2,
                     "renewal_date": acc.get("renewal_date"), "details": verdict.get("renewal")})
        if r.get("notify") == "slack_dm" and owner["slack"]:
            acts.append({"type": "slack.dm", "to": owner["slack"], "template": f"{cat}_alert",
                         "after": "salesforce.create_task"})
    elif cat in ("bug", "security_incident", "feature_request"):
        labels = ["ai-triage"] + list(r.get("labels", []))
        if verdict.get("_override_reasons"):
            labels.append("tier-override")
        acts.append({"type": "jira.create_issue", "project": r["project"], "issue_type": r["issue_type"],
                     "priority": priority if cat != "feature_request" else "P4", "labels": labels,
                     "account": acc.get("name"), "account_sf_id": acc.get("sf_id"),
                     "summary": verdict.get("summary"), "override_reasons": verdict.get("_override_reasons", [])})
        if cat == "bug":
            acts.append({"type": "slack.post", "channel": r["notify_channel"], "template": "bug_created",
                         "after": "jira.create_issue"})
        if cat == "security_incident":
            acts.append({"type": "slack.post", "channel": r["details_to"], "template": "security_details"})
    elif cat in ("billing_question", "how_to"):
        acts.append({"type": "salesforce.create_case", "queue": r.get("queue"), "account_sf_id": acc.get("sf_id"),
                     "subject": verdict.get("summary")})
    else:
        acts.append({"type": "human_review", "reason": "No automatic route for this category"})
    return acts


def decide(verdict: dict, account: dict | None, scan: dict, policy: dict, phase: str,
           message_id: str = "msg", sender_verified: bool = True, follow_up_of: dict | None = None,
           sample_draw: float = 1.0) -> Decision:
    v = copy.deepcopy(verdict)           # never mutate the caller's verdict
    ph = policy["phases"][phase]
    always = policy["always_hitl"]
    cat = v.get("category", "other")
    cats = [cat] + list(v.get("secondary_categories", []))

    # Priority: severity from the model, then the tier rule in code.
    sev_p, prio, overrides = None, None, []
    if "security_incident" in cats:
        sev_p = prio = "P1"
    elif "bug" in cats:
        sev_p = v.get("suggested_priority") or "P3"
        prio, overrides = final_priority(sev_p, account, policy, sender_verified)
    v["_override_reasons"] = overrides

    # Plan every action for every intent.
    actions = plan_actions(cat, account, prio, v, policy, follow_up_of)
    for sec in v.get("secondary_categories", []):
        actions += plan_actions(sec, account, prio, v, policy)
    page = bool(sev_p in policy["paging"]["page_when_severity"] or set(cats) & set(policy["paging"]["page_categories"]))
    if page:
        actions.append({"type": "pagerduty.trigger", "service": policy["paging"]["service"], "severity": sev_p})
    if account and sender_verified and not follow_up_of:
        actions.append({"type": "customer.ack", "template": "ack_v1"})

    # Why a human must approve external writes.
    reasons: list[str] = []
    if not account and always["when_unknown_sender"]:
        reasons.append("unknown_sender")
    if account and not sender_verified and always["when_unverified_sender"]:
        reasons.append("unverified_sender")
    if cat in always["categories"]:
        reasons.append(f"sensitive_category:{cat}")
    if scan.get("pii_detected") and always["when_pii_detected"]:
        reasons.append("pii_detected:" + ",".join(scan.get("pii_found", [])))
    if (scan.get("injection_suspected") or v.get("injection_attempt")) and always["when_injection_suspected"]:
        reasons.append("injection_suspected")
    if v.get("confidence", 0) < always["when_confidence_below"]:
        reasons.append(f"low_confidence:{v.get('confidence')}")
    if v.get("secondary_categories") and always["when_multi_intent"]:
        reasons.append("multi_intent")
    if v.get("_meta", {}).get("disagreement") and always.get("when_model_disagreement"):
        reasons.append("model_disagreement")

    # Account health from the unified ticket history (docs/specs/unified-tickets.md): a request from an
    # account already at high churn risk always gets a person, and its supervisor hears about it.
    ah = policy.get("account_health") or {}
    health = (account or {}).get("health") or {}
    if ah.get("enabled") and health.get("level") in ah.get("review_levels", ["high"]):
        reasons.append(f"churn_risk_account:{health['level']}")
        sup = (account or {}).get("supervisor_slack")
        if ah.get("notify_supervisor") and sup and "cancellation_risk" not in cats:
            actions.append({"type": "slack.dm", "to": sup, "template": "churn_watch",
                            "risk_reasons": list(health.get("reasons", []))[:3]})

    post_review = False
    if not ph["run_external"]:
        reasons.append(f"phase:{phase}")
    elif not ph["auto_approve"]:
        reasons.append(f"phase:{phase}")
    elif not reasons:
        if cat not in ph["auto_approve_categories"]:
            reasons.append(f"phase:{phase}:category_not_auto")
        elif v.get("confidence", 0) < ph["auto_approve_min_confidence"]:
            reasons.append(f"phase:{phase}:below_threshold")
        else:
            post_review = sample_draw < ph.get("post_review_sample_rate", 0)

    classes = policy["action_classes"]
    for i, a in enumerate(actions):
        t = a["type"]
        a["id"] = _key(message_id, t, i)          # idempotency key: same message -> same key, every retry
        if a.get("after"):                        # run only after the record it announces exists
            dep = next((b for b in reversed(actions[:i]) if b["type"] == a["after"]), None)
            a["after"] = dep["id"] if dep else None
        a["risk"] = ("internal" if t in classes["internal"] else "customer_ack" if t in classes["customer_ack"]
                     else "external" if t in classes["external"] else "review")
        if a["risk"] == "internal" or a["risk"] == "customer_ack":
            a["needs_approval"] = False
            a["runs"] = ph["run_internal"]
        elif a["risk"] == "external":
            a["needs_approval"] = bool(reasons)
            a["runs"] = ph["run_external"]
        else:
            a["needs_approval"], a["runs"] = True, False

    sla = policy["sla_hours"]
    top = bool(tier_matches(account, policy))
    first = (sla["first_response_top_account"] if top else sla["first_response"]).get(prio or "P3")
    return Decision(category=cat, priority=prio, severity_priority=sev_p, override_reasons=overrides,
                    actions=actions, approval_reasons=reasons, requires_approval=bool(reasons), phase=phase,
                    post_review=post_review, page=page,
                    sla={"approval_hours": sla["approval"].get(prio or "", sla["approval"]["default"]),
                         "first_response_hours": first})
