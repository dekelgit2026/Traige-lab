# Triage policy and priority rules

All rules live in `config/policy.yaml`; `services/triage/app/policy.py` applies them.
The model never sees an account's tier and cannot change any rule.

## Categories and routes

| Category | Route | Owner |
|---|---|---|
| renewal | Salesforce Task on the open renewal Opportunity (or the Account), due in 2 days, + Slack DM | CSM; supervisor when no CSM |
| bug | Jira SUP Bug with priority, + post in `#support-escalations` after the issue exists | Support |
| security_incident | Minimal Jira SUP Bug labelled `security` (summary only) + details to `#security-private`; always P1, always pages | Security on-call |
| cancellation_risk | Salesforce Task + Slack DM | Supervisor |
| legal | Salesforce Task | Supervisor |
| billing_question, how_to | Salesforce Case (Billing / Support queue) | Queue |
| feature_request | Jira SUP Task labelled `idea`, P4 | Product |
| other | Human review only | Approver |

A message with two requests (e.g. renewal + bug) gets the actions of both.
A reply in a known thread adds a Jira comment or Salesforce note instead of a new record.

## Priority

1. **Severity** (from the model's structured assessment):

| Priority | Rule |
|---|---|
| P1 | Outage, data loss, security exposure, or all users blocked in production |
| P2 | Major feature broken for many users, no workaround |
| P3 | Partly broken or some users affected, workaround exists |
| P4 | Cosmetic, typo, minor annoyance |

2. **Tier rule** (code), applied only when the sender is verified:
   - `force_p1` (default, the original requirement): VIP, ICP or ARR >= $250k -> P1. The ticket keeps the label `tier-override` and states the severity-only priority.
   - `floor` (recommended alternative): VIP at least P2, ICP at least P3, top billing at least P2.
   - `off`.
3. **Paging** follows severity, not the tier rule: only severity P1 and security incidents page on-call. A cosmetic VIP bug is a P1 ticket with a 1-hour response, not a 2 a.m. page.
4. **Approver edits** win: an approver's explicit priority replaces both.

## SLAs (hours)

| Priority | First response | Top account | Approval |
|---|---|---|---|
| P1 | 1 | 1 | 0.25 (escalate), page approver at 0.5 |
| P2 | 8 | 4 | 4 |
| P3 | 48 | 24 | 4 |
| P4 | 120 | 48 | 4 |

## Launch phases

| Phase | When | Internal notices and real P1 pages | External writes |
|---|---|---|---|
| shadow | Days 1 to 3 | Off | Off (logged only) |
| gated | Rest of weeks 1 to 2 | Run | Every one approved by a person |
| assisted | Weeks 3 to 6, after the eval gate | Run | Renewals and bugs >= 90% confidence with no flags run alone; 20% reviewed afterwards |
| autonomous | Week 7+, gate held 2 weeks | Run | Routine categories >= 85% with no flags run alone; 5% reviewed |

## Always a person (every phase)
Security, churn, legal and unclear messages; personal data found; injection
attempts; unknown or unverified senders; confidence under 75%; two requests in
one; the fast and strong models disagreeing.
