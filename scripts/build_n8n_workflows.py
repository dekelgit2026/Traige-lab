"""Generates the importable n8n workflows in n8n/workflows/.

Design: the triage service is the brain and the source of truth (state,
idempotency keys, approvals, escalation); n8n is the hands (triggers, Slack
approval cards, writes to Jira / Salesforce / Slack / PagerDuty / Twilio).

  01-intake            Gmail + Slack -> service intake -> label mail -> 02
  02-approval          pending requests -> Slack approve/reject card -> service decision -> 03
  03-run-actions       every minute + on demand: lease ready actions -> execute -> report result
  04-escalations       every 5 minutes: overdue approvals and failed actions -> Slack / page
  05-error-handler     any workflow error -> #triage-ops
  06-ask-the-data      "@ask-bot how many tickets are open?" -> service /v1/ask -> thread reply (read-only, own Slack app)
  08-daily-brief       weekdays 09:00: the ranked action queue -> one Slack message (off until someone turns it on)
  09-salesforce-lab-data   run by hand: invented customers and cases -> a Salesforce Developer org, safe to repeat

Node versions match the n8n instance checked on 2026-12-22. Run:
    python scripts/build_n8n_workflows.py
then import each file (n8n > Workflows > Import from file) and attach credentials
by the names below. Edit the "Config" node in each workflow once.
"""
import json
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "n8n" / "workflows"

CRED = {
    "svc": {"httpHeaderAuth": {"id": "", "name": "Triage service token"}},
    "slack": {"slackApi": {"id": "", "name": "Slack triage bot"}},
    "slack_ask": {"slackApi": {"id": "", "name": "Slack ask bot"}},
    "gmail": {"gmailOAuth2": {"id": "", "name": "Gmail support inbox"}},
    "jira": {"jiraSoftwareCloudApi": {"id": "", "name": "Jira triage-bot"}},
    "sf": {"salesforceOAuth2Api": {"id": "", "name": "Salesforce triage integration"}},
    "pd": {"httpCustomAuth": {"id": "", "name": "PagerDuty routing key"}},
    "twilio": {"httpBasicAuth": {"id": "", "name": "Twilio account"}},
    "hook": {"httpHeaderAuth": {"id": "", "name": "n8n webhook token"}},
}

CONFIG = {   # edit in the Config node after import; nothing secret lives here
    "service_url": "http://triage:8080",
    "jira_base_url": "https://YOUR-SITE.atlassian.net",
    "salesforce_instance_url": "https://YOUR-DOMAIN.develop.my.salesforce.com",
    "salesforce_api_version": "v62.0",
    "approvals_channel": "C0APPROVALS",
    "ops_channel": "C0TRIAGEOPS",
    "intake_channel": "C0CUSTREQ",
    "approver_slack_ids": "U0LEAD1,U0LEAD2",
    "twilio_account_sid": "AC_REPLACE_ME",
    "twilio_whatsapp_from": "whatsapp:+14155238886",
    "console_url": "http://localhost:8080/console",
}


def nid(wf, name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{wf}/{name}"))


def hook_id(key):
    """Stable webhookId for Slack trigger nodes. Without one n8n registers a path containing the node name
    ('slack%3A%20question') that no URL can match, so Slack's request URL would always return 404."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "triage-lab/" + key))


class WF:
    def __init__(self, key, name, tags):
        self.key, self.name, self.tags = key, name, tags
        self.nodes, self.conns = [], {}

    def add(self, name, type_, version, params, pos, cred=None, **extra):
        n = {"parameters": params, "id": nid(self.key, name), "name": name, "type": type_,
             "typeVersion": version, "position": pos, **extra}
        if cred:
            n["credentials"] = CRED[cred]
        self.nodes.append(n)
        return name

    def wire(self, src, dst, out=0):
        self.conns.setdefault(src, {"main": []})
        while len(self.conns[src]["main"]) <= out:
            self.conns[src]["main"].append([])
        self.conns[src]["main"][out].append({"node": dst, "type": "main", "index": 0})

    def chain(self, *names):
        for a, b in zip(names, names[1:]):
            self.wire(a, b)

    def dump(self, error_wf=True):
        settings = {"executionOrder": "v1", "saveDataSuccessExecution": "none", "saveDataErrorExecution": "all",
                    "saveManualExecutions": False, "executionTimeout": 300}
        if error_wf:
            settings["errorWorkflow"] = "REPLACE_WITH_05_ERROR_HANDLER_ID"
        return {"name": self.name, "nodes": self.nodes, "connections": self.conns, "settings": settings,
                "pinData": {}, "tags": [{"name": t} for t in self.tags]}


RETRY = {"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 5000}


def config_node(wf, pos):
    return wf.add("Config", "n8n-nodes-base.set", 3.4, {
        "mode": "raw", "jsonOutput": json.dumps(CONFIG, indent=2), "includeOtherFields": True, "options": {}}, pos)


def svc(wf, name, method, path_expr, body_expr, pos, **kw):
    p = {"method": method, "url": "={{ $('Config').first().json.service_url }}" + path_expr,
         "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "options": {"timeout": 30000}}
    if body_expr:
        p.update(sendBody=True, specifyBody="json", jsonBody=body_expr)
    return wf.add(name, "n8n-nodes-base.httpRequest", 4.5, p, pos, "svc", **{**RETRY, **kw})


def cond(left, op_type, op, right=None):
    c = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"condition/{left}/{op_type}/{op}")), "leftValue": left, "operator": {"type": op_type, "operation": op}}
    if right is not None:
        c["rightValue"] = right
    if op in ("true", "false", "exists", "notExists", "empty", "notEmpty"):
        c["operator"]["singleValue"] = True
    return {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": [c], "combinator": "and"}


# ---------------------------------------------------------------------------
NORMALIZE_EMAIL = r"""// Gmail (simple=false) -> intake shape. Keeps the DMARC result so the service can verify the sender.
return $input.all().map(i => {
  const m = i.json;
  const from = (m.from && m.from.value && m.from.value[0]) ? m.from.value[0].address : '';
  const h = m.headers || {};
  return { json: {
    source_id: m.id, channel: 'email', sender: (from || '').toLowerCase(),
    subject: m.subject || '', text: (m.text || '').slice(0, 12000),
    thread_key: 'gmail:' + m.threadId,
    auth_results: String(h['authentication-results'] || h['arc-authentication-results'] || ''),
    received_at: m.date, gmail_id: m.id,
  }};
});"""

NORMALIZE_SLACK = r"""// Slack message event -> intake shape. Thread replies are kept: the service links them as follow-ups.
const out = [];
for (const i of $input.all()) {
  const e = i.json;
  if (e.bot_id || (e.subtype && e.subtype !== 'thread_broadcast')) continue;   // bots, edits, joins
  out.push({ json: {
    source_id: e.channel + ':' + e.ts, channel: 'slack', sender: e.user, slack_channel: e.channel,
    subject: '', text: (e.text || '').slice(0, 12000),
    thread_key: 'slack:' + e.channel + ':' + (e.thread_ts || e.ts),
    received_at: new Date(Number(e.ts) * 1000).toISOString(),
  }});
}
return out;"""

ADD_SLACK_EMAIL = r"""// Merge the poster's profile email (from users.info) into the message; the service maps it to an account.
const msgs = $('Normalize Slack').all();
return $input.all().map((u, idx) => {
  const m = msgs[idx].json;
  const email = (u.json.profile && u.json.profile.email) || (u.json.user && u.json.user.profile && u.json.user.profile.email) || '';
  return { json: { ...m, sender_email: email.toLowerCase() } };
});"""


def intake():
    wf = WF("01", "01 Intake: email and Slack", ["triage"])
    wf.add("Gmail: support inbox", "n8n-nodes-base.gmailTrigger", 1.4, {
        "pollTimes": {"item": [{"mode": "everyMinute"}]}, "simple": False,
        # readStatus 'both' + label exclusion: a person opening the mail first no longer hides it.
        "filters": {"q": "to:support@yourco.example -label:ai-triaged newer_than:3d", "readStatus": "both"},
        "options": {}}, [0, 0], "gmail")
    wf.add("Slack: intake channel", "n8n-nodes-base.slackTrigger", 1, {
        "trigger": ["message"], "watchWorkspace": False,
        "channelId": {"__rl": True, "mode": "id", "value": CONFIG["intake_channel"]}, "options": {}}, [0, 300], "slack", webhookId=hook_id("01-slack-intake"))
    config_node(wf, [220, 0])
    wf.add("Config ", "n8n-nodes-base.set", 3.4, {"mode": "raw", "jsonOutput": json.dumps(CONFIG, indent=2),
                                                  "includeOtherFields": True, "options": {}}, [220, 300])
    wf.add("Normalize email", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": NORMALIZE_EMAIL}, [440, 0])
    wf.add("Normalize Slack", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": NORMALIZE_SLACK}, [440, 300])
    wf.add("Slack: poster profile", "n8n-nodes-base.slack", 2.7, {
        "resource": "user", "operation": "info", "user": {"__rl": True, "mode": "id", "value": "={{ $json.sender }}"}},
        [660, 300], "slack", **RETRY)
    wf.add("Add poster email", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": ADD_SLACK_EMAIL}, [880, 300])
    body = ("={{ JSON.stringify({source_id:$json.source_id, channel:$json.channel, sender:$json.sender, sender_email:$json.sender_email, "
            "subject:$json.subject, text:$json.text, thread_key:$json.thread_key, slack_channel:$json.slack_channel, "
            "auth_results:$json.auth_results, received_at:$json.received_at}) }}")
    svc(wf, "Service: intake (email)", "POST", "/v1/intake", body, [660, 0])
    svc(wf, "Service: intake (Slack)", "POST", "/v1/intake", body, [1100, 300])
    wf.add("Gmail: label ai-triaged", "n8n-nodes-base.gmail", 2.2, {
        "resource": "message", "operation": "addLabels",
        "messageId": "={{ $('Normalize email').item.json.gmail_id }}", "labelIds": ["REPLACE_WITH_ai-triaged_LABEL_ID"]},
        [880, 0], "gmail", **RETRY)
    for src, pos in (("Gmail: label ai-triaged", [1100, 0]), ("Service: intake (Slack)", [1320, 300])):
        name = "To approval (email)" if "Gmail" in src else "To approval (Slack)"
        ref = "Service: intake (email)" if "Gmail" in src else "Service: intake (Slack)"
        wf.add(name, "n8n-nodes-base.executeWorkflow", 1.2, {
            "workflowId": {"__rl": True, "mode": "id", "value": "REPLACE_WITH_02_APPROVAL_ID"},
            "workflowInputs": {"mappingMode": "defineBelow", "value": {"request_id": f"={{{{ $('{ref}').item.json.id }}}}"},
                               "schema": [{"id": "request_id", "displayName": "request_id", "type": "string"}]},
            "options": {"waitForSubWorkflow": False}}, pos)
        wf.wire(src, name)
    wf.chain("Gmail: support inbox", "Config", "Normalize email", "Service: intake (email)", "Gmail: label ai-triaged")
    wf.chain("Slack: intake channel", "Config ", "Normalize Slack", "Slack: poster profile", "Add poster email", "Service: intake (Slack)")
    return wf


APPROVAL_MSG = r"""// Builds the Slack approval card text. Customer and model text is escaped so a
// customer cannot inject <!here>, mentions or fake links into the card.
const r = $('Service: get request').first().json;
const rec = r.record;
const esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const acc = rec.account;
const d = rec.decision;
const label = {
  'salesforce.create_task': a => `Salesforce task for ${a.owner}${a.owner_is_fallback ? ' (no CSM: supervisor)' : ''}`,
  'salesforce.create_case': a => `Salesforce case, ${a.queue} queue`,
  'salesforce.add_note': a => 'Note on the existing Salesforce record',
  'jira.create_issue': a => `Jira ${a.project} ${a.issue_type}, ${a.priority}`,
  'jira.add_comment': a => `Comment on ${a.issue_key}`,
  'slack.post': a => `Post in ${a.channel}`, 'slack.dm': a => 'DM the owner',
  'pagerduty.trigger': a => 'Page on-call', 'customer.ack': a => 'Fixed acknowledgement to the customer',
  'human_review': a => 'No automatic route: handle by hand',
};
const lines = r.actions.map(a => `${a.status === 'awaiting_approval' ? '• *needs approval*' : '• runs now'} ${(label[a.type] || (x => x.type))(a.payload)}`);
const prio = d.priority ? `*Priority:* ${d.priority}` + (d.override_reasons.length ? ` (tier rule: ${d.override_reasons.join(', ')}; severity alone: ${d.severity_priority})` : '') : '';
const text = [
  `*${acc ? esc(acc.name) : 'Unknown sender'}* · ${rec.channel} · ${rec.sender_check.verified ? 'sender verified' : '*sender NOT verified*'}`,
  `*Category:* ${d.category} (${Math.round(rec.verdict.confidence * 100)}%)  ${prio}`,
  `*Why you are asked:* ${d.approval_reasons.join(', ')}`,
  `*Actions:*\n${lines.join('\n')}`,
  `>${esc(rec.redacted_text).slice(0, 2500).replace(/\n/g, '\n>')}`,
  `To change category, priority or owner, open the console: ${$('Config').first().json.console_url}/#${r.id}`,
].join('\n');
return [{ json: { text, request_id: r.id, approvers: $('Config').first().json.approver_slack_ids.split(',') } }];"""


def approval():
    wf = WF("02", "02 Approval in Slack", ["triage"])
    wf.add("From intake", "n8n-nodes-base.executeWorkflowTrigger", 1.1, {
        "inputSource": "workflowInputs", "workflowInputs": {"values": [{"name": "request_id"}]}}, [0, 0])
    wf.add("From service (voice)", "n8n-nodes-base.webhook", 2.3, {
        "httpMethod": "POST", "path": "triage-approval", "responseMode": "onReceived", "authentication": "headerAuth",
        "options": {}}, [0, 220], "hook")
    wf.add("Request id", "n8n-nodes-base.set", 3.4, {"mode": "raw", "jsonOutput":
           "={{ JSON.stringify({request_id: $json.request_id || ($json.body && $json.body.request_id)}) }}", "options": {}}, [220, 110])
    config_node(wf, [440, 110])
    svc(wf, "Service: get request", "GET", "/v1/requests/{{ $('Request id').item.json.request_id }}", None, [660, 110])
    wf.add("Waiting for approval?", "n8n-nodes-base.if", 2.4, {
        "conditions": cond("={{ $json.status }}", "string", "equals", "pending_approval"), "options": {}}, [880, 110])
    wf.add("Build card", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": APPROVAL_MSG}, [1100, 0])
    wf.add("Slack: approve or reject", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "sendAndWait", "authentication": "accessToken", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Config').first().json.approvals_channel }}"},
        "message": "={{ $json.text }}", "responseType": "approval",
        "approvalOptions": {"values": {"approvalType": "double", "approveLabel": "Approve", "disapproveLabel": "Reject"}},
        "captureResponder": True, "approvers": "={{ $json.approvers }}",
        "unauthorizedReplyText": "Only listed approvers can decide on triage requests.",
        "postDecisionBehavior": "showOutcome",
        # Escalation is handled by 04-escalations from the service's due times; the card stays open up to 24h.
        "options": {"limitWaitTime": {"values": {"limitType": "afterTimeInterval", "resumeAmount": 24, "resumeUnit": "hours"}},
                    "appendAttribution": False}}, [1320, 0], "slack")
    wf.add("Answered?", "n8n-nodes-base.if", 2.4, {
        "conditions": cond("={{ $json.data && $json.data.approved !== undefined }}", "boolean", "true"), "options": {}}, [1540, 0])
    svc(wf, "Service: record decision", "POST", "/v1/requests/{{ $('Build card').item.json.request_id }}/decision",
        "={{ JSON.stringify({approver: ($json.data.user && $json.data.user.id) || 'unknown', "
        "outcome: $json.data.approved ? 'approved' : 'rejected', reason: $json.data.approved ? null : 'Rejected in Slack'}) }}",
        [1760, -60])
    wf.add("Run actions now", "n8n-nodes-base.executeWorkflow", 1.2, {
        "workflowId": {"__rl": True, "mode": "id", "value": "REPLACE_WITH_03_RUN_ACTIONS_ID"},
        "workflowInputs": {"mappingMode": "defineBelow", "value": {}, "schema": []},
        "options": {"waitForSubWorkflow": False}}, [1980, 110])
    wf.chain("From intake", "Request id")
    wf.chain("From service (voice)", "Request id", "Config", "Service: get request", "Waiting for approval?")
    wf.wire("Waiting for approval?", "Build card", 0)
    wf.wire("Waiting for approval?", "Run actions now", 1)
    wf.chain("Build card", "Slack: approve or reject", "Answered?")
    wf.wire("Answered?", "Service: record decision", 0)
    wf.wire("Service: record decision", "Run actions now")
    return wf


PREPARE = r"""// One leased action -> the exact HTTP call to make. Idempotency key = action id.
const cfg = $('Config').first().json;
const a = $json;                       // leased action, with .payload and .request (the stored record)
const p = a.payload, rec = a.request || {}, acc = rec.account || {};
const key = a.id, tag = 'tri-' + key;
const jiraPrio = {P1: 'Highest', P2: 'High', P3: 'Medium', P4: 'Low'};
const sf = `${cfg.salesforce_instance_url}/services/data/${cfg.salesforce_api_version}`;
const adf = t => ({type: 'doc', version: 1, content: [{type: 'paragraph', content: [{type: 'text', text: String(t).slice(0, 30000)}]}]});
const desc = `${rec.redacted_text || ''}\n\nCategory: ${rec.decision ? rec.decision.category : ''}. ` +
  (p.override_reasons && p.override_reasons.length ? `Priority set by tier rule (${p.override_reasons.join(', ')}); severity alone: ${rec.decision.severity_priority}. ` : '') +
  `Triage request ${a.request_id}. Personal data is redacted; approvers see originals in the console.`;
let out = {action_id: key, type: a.type, group: 'review'};
switch (a.type) {
  case 'jira.create_issue':
    out = {...out, group: 'jira_create',
      check_url: `${cfg.jira_base_url}/rest/api/3/search/jql?jql=${encodeURIComponent('labels = "' + tag + '"')}&fields=key`,
      url: `${cfg.jira_base_url}/rest/api/3/issue`,
      body: {fields: {project: {key: p.project}, issuetype: {name: p.issue_type},
        summary: `[${acc.name || 'Unknown'}] ${(rec.verdict && rec.verdict.summary) || 'Customer request'}`.slice(0, 250),
        priority: {name: jiraPrio[p.priority] || 'Medium'}, labels: [...(p.labels || []), tag], description: adf(desc)}}};
    break;
  case 'jira.add_comment':
    out = {...out, group: 'jira_comment', url: `${cfg.jira_base_url}/rest/api/3/issue/${p.issue_key}/comment`,
      body: {body: adf('Customer follow-up (' + tag + '):\n' + (rec.redacted_text || ''))}};
    break;
  case 'salesforce.create_task': case 'salesforce.add_note': {
    const soql = `SELECT Id FROM Task WHERE Triage_Key__c = '${key}' LIMIT 1`;
    out = {...out, group: 'sf_task', check_url: `${sf}/query?q=${encodeURIComponent(soql)}`,
      opp_url: `${sf}/query?q=${encodeURIComponent(`SELECT Id FROM Opportunity WHERE AccountId = '${p.account_sf_id || acc.sf_id}' AND Type = 'Renewal' AND IsClosed = false ORDER BY CloseDate LIMIT 1`)}`,
      url: `${sf}/sobjects/Task`,
      body: {Subject: p.subject || 'Customer follow-up', OwnerId: p.owner_sf_user_id || undefined,
             WhatId: p.record_id || p.account_sf_id || acc.sf_id, ActivityDate: new Date(Date.now() + 2 * 864e5).toISOString().slice(0, 10),
             Priority: 'High', Status: 'Not Started', Description: desc.slice(0, 31000), Triage_Key__c: key}};
    break; }
  case 'salesforce.create_case':
    out = {...out, group: 'sf_case', url: `${sf}/sobjects/Case/Triage_Key__c/${key}`,     // upsert by external id
      body: {Subject: (p.subject || 'Customer request').slice(0, 255), AccountId: p.account_sf_id || acc.sf_id,
             Origin: rec.channel === 'email' ? 'Email' : 'Web', Description: desc.slice(0, 31000), Type: p.queue}};
    break;
  case 'slack.post': case 'slack.dm': {
    const t = {bug_created: `New ${rec.decision.priority} bug for *${acc.name || 'unknown'}*: ${$json.depends_on_external_id || ''}`,
      renewal_alert: `Renewal request from *${acc.name}* (renews ${acc.renewal_date}). Salesforce task created.`,
      cancellation_risk_alert: `Churn risk: *${acc.name}* mentioned cancelling or not renewing. Task assigned to you.`,
      security_details: `Security report from *${acc.name || 'unknown'}* (request ${a.request_id}). Details are in the console; do not paste them into Jira.`,
      churn_watch: `Heads-up: *${acc.name || 'unknown'}* is at high churn risk (${(p.risk_reasons || []).join('; ') || 'see account view'}). A new request from them (${a.request_id}) is waiting for approval.`}[p.template] || 'Triage update';
    out = {...out, group: 'slack', channel: p.type === 'slack.dm' ? p.to : (p.channel || '').replace('#', ''), text: t};
    break; }
  case 'pagerduty.trigger':
    out = {...out, group: 'pagerduty', url: 'https://events.pagerduty.com/v2/enqueue',
      body: {event_action: 'trigger', dedup_key: key,           // PagerDuty dedupes retries by this key
             payload: {summary: `${rec.decision.category} ${p.severity || ''} for ${acc.name || 'unknown'} (triage ${a.request_id})`.slice(0, 1024),
                       severity: 'critical', source: 'triage-service'}}};
    break;
  case 'customer.ack': {
    const text = `Thanks, we've received your request (reference ${a.request_id.slice(-8).toUpperCase()}). A member of our team will follow up.`;
    if (rec.channel === 'email') out = {...out, group: 'ack_email', message_id: rec.source_id, text};
    else if (rec.channel === 'slack') out = {...out, group: 'ack_slack', thread_key: rec.thread_key, text};
    else out = {...out, group: 'ack_whatsapp', url: `https://api.twilio.com/2010-04-01/Accounts/${cfg.twilio_account_sid}/Messages.json`,
                to: 'whatsapp:' + rec.sender, from: cfg.twilio_whatsapp_from, text};
    break; }
}
return [{json: out}];"""


def run_actions():
    wf = WF("03", "03 Run actions", ["triage"])
    wf.add("Every minute", "n8n-nodes-base.scheduleTrigger", 1.2, {"rule": {"interval": [{"field": "minutes", "minutesInterval": 1}]}}, [0, 0])
    wf.add("After approval", "n8n-nodes-base.executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}, [0, 200])
    config_node(wf, [220, 100])
    svc(wf, "Service: lease actions", "POST", "/v1/actions/lease?limit=20", None, [440, 100])
    wf.add("One item per action", "n8n-nodes-base.splitOut", 1, {"fieldToSplitOut": "$json", "options": {}}, [660, 100],
           alwaysOutputData=False)
    wf.add("Prepare call", "n8n-nodes-base.code", 2, {"mode": "runOnceForEachItem", "jsCode": PREPARE}, [880, 100])
    groups = ["jira_create", "jira_comment", "sf_task", "sf_case", "slack", "pagerduty", "ack_email", "ack_slack", "ack_whatsapp"]
    wf.add("By target", "n8n-nodes-base.switch", 3.5, {"mode": "rules", "rules": {"values": [
        {"conditions": cond("={{ $json.group }}", "string", "equals", g), "renameOutput": True, "outputKey": g} for g in groups]},
        "options": {"fallbackOutput": "extra", "renameFallbackOutput": "review"}}, [1100, 100])

    def http(name, method, url, body, cred_type, pos, cred):
        p = {"method": method, "url": url, "authentication": "predefinedCredentialType", "nodeCredentialType": cred_type,
             "options": {"timeout": 30000}}
        if cred_type in ("httpCustomAuth", "httpBasicAuth"):
            p.update(authentication="genericCredentialType", genericAuthType=cred_type)
            p.pop("nodeCredentialType")
        if body:
            p.update(sendBody=True, specifyBody="json", jsonBody=body)
        return wf.add(name, "n8n-nodes-base.httpRequest", 4.5, p, pos, cred, onError="continueErrorOutput")

    def report(name, ext_expr, pos, src):
        svc(wf, name, "POST", "/v1/actions/{{ $('Prepare call').item.json.action_id }}/result",
            "={{ JSON.stringify({status: 'done', external_id: " + ext_expr + "}) }}", pos)
        wf.wire(src, name)

    fail = svc(wf, "Report failure", "POST", "/v1/actions/{{ $('Prepare call').item.json.action_id }}/result",
               "={{ JSON.stringify({status: 'failed', error: String(($json.error && ($json.error.message || $json.error.description)) || 'error').slice(0, 500)}) }}",
               [1980, 700])
    y = -500
    # Jira create: look up by idempotency label first
    http("Jira: already created?", "GET", "={{ $json.check_url }}", None, "jiraSoftwareCloudApi", [1320, y], "jira")
    wf.add("Jira: exists?", "n8n-nodes-base.if", 2.4, {"conditions": cond("={{ ($json.issues || []).length > 0 }}", "boolean", "true"), "options": {}}, [1540, y])
    http("Jira: create issue", "POST", "={{ $('Prepare call').item.json.url }}", "={{ JSON.stringify($('Prepare call').item.json.body) }}",
         "jiraSoftwareCloudApi", [1760, y + 60], "jira")
    report("Done: existing Jira", "$json.issues[0].key", [1760, y - 60], "Jira: exists?")
    report("Done: Jira created", "$json.key", [1980, y + 60], "Jira: create issue")
    wf.wire("By target", "Jira: already created?", 0)
    wf.wire("Jira: already created?", "Jira: exists?")
    wf.wire("Jira: exists?", "Jira: create issue", 1)
    wf.wire("Jira: create issue", "Report failure", 1)
    wf.wire("Jira: already created?", "Report failure", 1)
    y += 220
    http("Jira: add comment", "POST", "={{ $json.url }}", "={{ JSON.stringify($json.body) }}", "jiraSoftwareCloudApi", [1320, y], "jira")
    report("Done: comment", "$json.id", [1540, y], "Jira: add comment")
    wf.wire("By target", "Jira: add comment", 1)
    wf.wire("Jira: add comment", "Report failure", 1)
    y += 220
    http("SF: task exists?", "GET", "={{ $json.check_url }}", None, "salesforceOAuth2Api", [1320, y], "sf")
    wf.add("SF: found?", "n8n-nodes-base.if", 2.4, {"conditions": cond("={{ $json.totalSize > 0 }}", "boolean", "true"), "options": {}}, [1540, y])
    http("SF: renewal opportunity", "GET", "={{ $('Prepare call').item.json.opp_url }}", None, "salesforceOAuth2Api", [1760, y + 60], "sf")
    http("SF: create task", "POST", "={{ $('Prepare call').item.json.url }}",
         "={{ JSON.stringify(Object.assign({}, $('Prepare call').item.json.body, ($json.records && $json.records.length && $('Prepare call').item.json.type === 'salesforce.create_task') ? {WhatId: $json.records[0].Id} : {})) }}",
         "salesforceOAuth2Api", [1980, y + 60], "sf")
    report("Done: existing task", "$json.records[0].Id", [1760, y - 60], "SF: found?")
    report("Done: task created", "$json.id", [2200, y + 60], "SF: create task")
    wf.wire("By target", "SF: task exists?", 2)
    wf.wire("SF: task exists?", "SF: found?")
    wf.wire("SF: found?", "SF: renewal opportunity", 1)
    wf.wire("SF: renewal opportunity", "SF: create task")
    for n in ("SF: task exists?", "SF: renewal opportunity", "SF: create task"):
        wf.wire(n, "Report failure", 1)
    y += 220
    http("SF: upsert case", "PATCH", "={{ $json.url }}", "={{ JSON.stringify($json.body) }}", "salesforceOAuth2Api", [1320, y], "sf")
    report("Done: case", "$json.id || 'existing'", [1540, y], "SF: upsert case")
    wf.wire("By target", "SF: upsert case", 3)
    wf.wire("SF: upsert case", "Report failure", 1)
    y += 220
    wf.add("Slack: send", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $json.channel }}"}, "text": "={{ $json.text }}",
        "otherOptions": {"includeLinkToWorkflow": False}}, [1320, y], "slack", onError="continueErrorOutput")
    report("Done: Slack", "$json.ts || ($json.message && $json.message.ts)", [1540, y], "Slack: send")
    wf.wire("By target", "Slack: send", 4)
    wf.wire("Slack: send", "Report failure", 1)
    y += 220
    http("PagerDuty: trigger", "POST", "={{ $json.url }}", "={{ JSON.stringify($json.body) }}", "httpCustomAuth", [1320, y], "pd")
    report("Done: page", "$json.dedup_key", [1540, y], "PagerDuty: trigger")
    wf.wire("By target", "PagerDuty: trigger", 5)
    wf.wire("PagerDuty: trigger", "Report failure", 1)
    y += 220
    wf.add("Gmail: fixed reply", "n8n-nodes-base.gmail", 2.2, {
        "resource": "message", "operation": "reply", "messageId": "={{ $('Prepare call').item.json.message_id }}",
        "emailType": "text", "message": "={{ $json.text }}", "options": {"appendAttribution": False}},
        [1320, y], "gmail", onError="continueErrorOutput")
    report("Done: email ack", "$json.id", [1540, y], "Gmail: fixed reply")
    wf.wire("By target", "Gmail: fixed reply", 6)
    wf.wire("Gmail: fixed reply", "Report failure", 1)
    y += 220
    wf.add("Slack: eyes reaction", "n8n-nodes-base.slack", 2.7, {
        "resource": "reaction", "operation": "add",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $json.thread_key.split(':')[1] }}"},
        "timestamp": "={{ $json.thread_key.split(':')[2] }}", "name": "eyes"}, [1320, y], "slack", onError="continueErrorOutput")
    report("Done: Slack ack", "'eyes'", [1540, y], "Slack: eyes reaction")
    wf.wire("By target", "Slack: eyes reaction", 7)
    wf.wire("Slack: eyes reaction", "Report failure", 1)
    y += 220
    p = {"method": "POST", "url": "={{ $json.url }}", "authentication": "genericCredentialType", "genericAuthType": "httpBasicAuth",
         "sendBody": True, "contentType": "form-urlencoded",
         "bodyParameters": {"parameters": [{"name": "To", "value": "={{ $json.to }}"}, {"name": "From", "value": "={{ $json.from }}"},
                                           {"name": "Body", "value": "={{ $json.text }}"}]}, "options": {}}
    wf.add("Twilio: WhatsApp ack", "n8n-nodes-base.httpRequest", 4.5, p, [1320, y], "twilio", onError="continueErrorOutput")
    report("Done: WhatsApp ack", "$json.sid", [1540, y], "Twilio: WhatsApp ack")
    wf.wire("By target", "Twilio: WhatsApp ack", 8)
    wf.wire("Twilio: WhatsApp ack", "Report failure", 1)
    # 'review' fallback: human_review actions are never leased (they need approval and never run)
    wf.chain("Every minute", "Config", "Service: lease actions", "One item per action", "Prepare call", "By target")
    wf.wire("After approval", "Config")
    return wf


def escalations():
    wf = WF("04", "04 Escalations", ["triage"])
    wf.add("Every 5 minutes", "n8n-nodes-base.scheduleTrigger", 1.2, {"rule": {"interval": [{"field": "minutes", "minutesInterval": 5}]}}, [0, 0])
    config_node(wf, [220, 0])
    svc(wf, "Service: escalations", "GET", "/v1/escalations", None, [440, 0])
    wf.add("One item each", "n8n-nodes-base.splitOut", 1, {"fieldToSplitOut": "$json", "options": {}}, [660, 0])
    wf.add("Page approver?", "n8n-nodes-base.if", 2.4, {"conditions": cond("={{ $json.level }}", "string", "equals", "page_approver"), "options": {}}, [880, 0])
    wf.add("Slack: remind approvers", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Config').first().json.approvals_channel }}"},
        "text": "={{ ($json.priority === 'P1' ? '<!here> ' : '') + ($json.kind === 'approval_overdue' ? `${$json.priority || ''} request ${$json.request_id} has waited ${$json.minutes_overdue} min past its approval time.` : `Action ${$json.type} failed 3 times for ${$json.request_id}: ${String($json.error || '').slice(0,200)}`) + ' ' + $('Config').first().json.console_url + '/#' + $json.request_id }}",
        "otherOptions": {"includeLinkToWorkflow": False}}, [1100, 80], "slack")
    wf.add("PagerDuty: page approver", "n8n-nodes-base.httpRequest", 4.5, {
        "method": "POST", "url": "https://events.pagerduty.com/v2/enqueue", "authentication": "genericCredentialType",
        "genericAuthType": "httpCustomAuth", "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({event_action:'trigger', dedup_key:'approval-' + $json.request_id, payload:{summary:'P1 triage request waiting for approval: ' + $json.request_id, severity:'critical', source:'triage-service'}}) }}",
        "options": {}}, [1100, -80], "pd")
    wf.chain("Every 5 minutes", "Config", "Service: escalations", "One item each", "Page approver?")
    wf.wire("Page approver?", "PagerDuty: page approver", 0)
    wf.wire("Page approver?", "Slack: remind approvers", 1)
    wf.wire("PagerDuty: page approver", "Slack: remind approvers")
    return wf


ASK_CLEAN = r"""// Slack app_mention -> a clean question. Bots and empty questions are dropped; the service limits the length.
const out = [];
for (const i of $input.all()) {
  const e = i.json;
  if (e.bot_id || e.subtype) continue;
  const question = String(e.text || '').replace(/<@[A-Z0-9]+>/g, '').trim().slice(0, 500);
  out.push({ json: { question: question || 'help', channel: e.channel, thread_ts: e.thread_ts || e.ts } });
}
return out;"""


def ask_the_data():
    wf = WF("06", "06 Ask the data", ["triage"])
    wf.add("Slack: question", "n8n-nodes-base.slackTrigger", 1, {
        "trigger": ["app_mention"], "watchWorkspace": True, "options": {}}, [0, 0], "slack_ask", webhookId=hook_id("06-slack-question"))
    config_node(wf, [220, 0])
    wf.add("Clean question", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": ASK_CLEAN}, [440, 0])
    svc(wf, "Service: ask", "POST", "/v1/ask", "={{ JSON.stringify({question: $json.question}) }}", [660, 0])
    wf.add("Slack: reply in thread", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Clean question').item.json.channel }}"},
        "text": "={{ $json.text }}",
        "otherOptions": {"includeLinkToWorkflow": False,
                         "thread_ts": {"replyValues": {"thread_ts": "={{ $('Clean question').item.json.thread_ts }}"}}}},
        [880, 0], "slack_ask")
    wf.chain("Slack: question", "Config", "Clean question", "Service: ask", "Slack: reply in thread")
    return wf


OPS_ALERT = r"""
const b = $input.first().json.body || $input.first().json;
const pick = (...k) => { for (const x of k) { if (b[x] !== undefined && b[x] !== null && b[x] !== '') return String(b[x]); } return ''; };
const name = pick('alert_rule_name', 'rule_name', 'alert_name', 'name', 'title') || 'LangSmith alert';
const detail = pick('description', 'message', 'text', 'summary');
const link = pick('url', 'alert_url', 'link', 'project_url');
let raw = ''; try { raw = JSON.stringify(b); } catch (e) { raw = ''; }
const text = ':rotating_light: *' + name + '*' + (detail ? '\n' + detail.slice(0, 300) : '')
  + (link ? '\nOpen it: ' + link : '')
  + '\nRunbook: OPS.md, "When the alert arrives": 1 pause, 2 open the newest failed trace, 3 what changed, 4 roll back, 5 write it down.'
  + (!detail && !link && raw ? '\n`' + raw.slice(0, 300) + '`' : '');
return [{ json: { text } }];
"""


def ops_alert():
    wf = WF("07", "07 Ops alert", ["triage"])
    wf.add("From LangSmith (webhook)", "n8n-nodes-base.webhook", 2.3, {
        "httpMethod": "POST", "path": "ops-alert", "responseMode": "onReceived", "authentication": "headerAuth",
        "options": {}}, [0, 0], "hook")
    config_node(wf, [220, 0])
    wf.add("Format alert", "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": OPS_ALERT}, [440, 0])
    wf.add("Slack: alert ops", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Config').first().json.ops_channel }}"},
        "text": "={{ $json.text }}", "otherOptions": {"includeLinkToWorkflow": False}}, [660, 0], "slack")
    wf.chain("From LangSmith (webhook)", "Config", "Format alert", "Slack: alert ops")
    return wf


def daily_brief():
    wf = WF("08", "08 Daily brief", ["triage"])
    wf.add("Weekdays at 09:00", "n8n-nodes-base.scheduleTrigger", 1.2, {"rule": {"interval": [{"field": "cronExpression", "expression": "0 9 * * 1-5"}]}}, [0, 0])
    wf.add("Test it now", "n8n-nodes-base.manualTrigger", 1, {}, [0, 180])
    config_node(wf, [220, 0])
    svc(wf, "Service: action queue", "GET", "/v1/insights?limit=5", None, [440, 0])
    wf.add("Slack: post the brief", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Config').first().json.ops_channel }}"},
        "text": "={{ $json.text }}", "otherOptions": {"includeLinkToWorkflow": False}}, [660, 0], "slack_ask")
    wf.chain("Weekdays at 09:00", "Config", "Service: action queue", "Slack: post the brief")
    wf.wire("Test it now", "Config")
    return wf


SF_PLAN = r"""// Invented lab data. AccountNumber and SuppliedCompany (Web Company) are standard fields that hold our own ids,
// so a second run finds the records instead of creating them again. No custom fields are needed.
const accounts = __ACCOUNTS__;
const cases = __CASES__;
const list = xs => xs.map(x => `'${x}'`).join(',');
const base = $json.salesforce_instance_url + '/services/data/' + $json.salesforce_api_version;
return [{ json: { base, accounts, cases,
  q_accounts: `SELECT Id, AccountNumber FROM Account WHERE AccountNumber IN (${list(accounts.map(a => a.AccountNumber))})`,
  q_cases: `SELECT Id, SuppliedCompany FROM Case WHERE SuppliedCompany IN (${list(cases.map(c => c.SuppliedCompany))})` } }];"""

SF_NEW_ACCOUNTS = r"""const have = new Set(($input.first().json.records || []).map(r => r.AccountNumber));
const records = $('Lab records').first().json.accounts.filter(a => !have.has(a.AccountNumber)).map(a => ({ attributes: { type: 'Account' }, ...a }));
return [{ json: { count: records.length, body: { allOrNone: true, records } } }];"""

SF_NEW_CASES = r"""const plan = $('Lab records').first().json;
const ids = Object.fromEntries($('SF: read accounts').first().json.records.map(r => [r.AccountNumber, r.Id]));
const have = new Set(($input.first().json.records || []).map(r => r.SuppliedCompany));
const records = plan.cases.filter(c => !have.has(c.SuppliedCompany)).map(({ account, ...c }) => ({ attributes: { type: 'Case' }, ...c, AccountId: ids[account] }));
return [{ json: { count: records.length, body: { allOrNone: true, records } } }];"""

SF_CHECK = r"""const bad = $input.all().map(i => i.json).flatMap(r => Array.isArray(r) ? r : [r]).filter(r => r.success === false);
if (bad.length) throw new Error('Salesforce refused a record: ' + JSON.stringify(bad[0].errors).slice(0, 300));
return [{ json: { ok: true } }];"""

SF_LINKS = r"""// Copy this output into scripts/set_links.py: it turns the dashboard's Salesforce ids into links to the real cases.
const records = $input.first().json.records;
return [{ json: { salesforce: { base: $('Config').first().json.salesforce_instance_url.replace('.my.salesforce.com', '.lightning.force.com') + '/lightning/r/Case/{id}/view',
  ids: Object.fromEntries(records.map(r => [r.SuppliedCompany, r.Id])) } } }];"""


def salesforce_seed():
    """Loads the lab's customers and cases into a Developer Edition org, using only n8n's Salesforce sign-in."""
    data = Path(__file__).resolve().parents[1] / "data"
    accs = json.loads((data / "accounts.json").read_text(encoding="utf-8"))["accounts"]
    num = {a["sf_id"]: a["id"] for a in accs}
    accounts = [{"Name": a["name"], "AccountNumber": a["id"], "Website": f"https://{a['domain']}",
                 "Description": f"Invented lab data. Tier: {a['tier']}. ARR: {a['arr_usd']} USD. Renews: {a['renewal_date']}."} for a in accs]
    recs = json.loads((data / "tickets" / "salesforce_cases.json").read_text(encoding="utf-8"))["records"]
    cases = [{"account": num[r["AccountId"]], "SuppliedCompany": r["Id"], "Subject": r["Subject"], "Status": r["Status"], "Priority": r["Priority"], "Origin": "Email",
              "Description": f"{r['Description']}\n\nInvented lab data. Dashboard id: {r['Id']}. Opened: {r['CreatedDate'][:10]}."
                             + (f" Linked bug: {r['Jira_Key__c']}." if r.get("Jira_Key__c") else "")}
             for r in recs if r["Status"] != "Closed" or r.get("Jira_Key__c")]
    wf = WF("09", "09 Load lab data into Salesforce", ["triage", "lab"])

    def sf(name, method, path, body, pos, query=None):
        p = {"method": method, "url": "={{ $('Lab records').first().json.base }}" + path, "authentication": "predefinedCredentialType",
             "nodeCredentialType": "salesforceOAuth2Api", "options": {"timeout": 30000}}
        if query:
            p.update(sendQuery=True, queryParameters={"parameters": [{"name": "q", "value": "={{ $('Lab records').first().json." + query + " }}"}]})
        if body:
            p.update(sendBody=True, specifyBody="json", jsonBody=body)
        wf.add(name, "n8n-nodes-base.httpRequest", 4.5, p, pos, "sf")

    code = lambda name, js, pos: wf.add(name, "n8n-nodes-base.code", 2, {"mode": "runOnceForAllItems", "jsCode": js}, pos)  # noqa: E731
    some = lambda name, pos: wf.add(name, "n8n-nodes-base.if", 2.4, {"conditions": cond("={{ $json.count }}", "number", "gt", 0), "options": {}}, pos)  # noqa: E731
    body = "={{ JSON.stringify($json.body) }}"
    wf.add("Run once", "n8n-nodes-base.manualTrigger", 1, {}, [0, 0])
    config_node(wf, [200, 0])
    code("Lab records", SF_PLAN.replace("__ACCOUNTS__", json.dumps(accounts)).replace("__CASES__", json.dumps(cases)), [400, 0])
    sf("SF: which accounts exist?", "GET", "/query", None, [600, 0], "q_accounts")
    code("Missing accounts", SF_NEW_ACCOUNTS, [800, 0])
    some("Any accounts to add?", [1000, 0])
    sf("SF: add accounts", "POST", "/composite/sobjects", body, [1200, -120])
    code("Accounts accepted?", SF_CHECK, [1400, -120])
    sf("SF: read accounts", "GET", "/query", None, [1600, 0], "q_accounts")
    sf("SF: which cases exist?", "GET", "/query", None, [1800, 0], "q_cases")
    code("Missing cases", SF_NEW_CASES, [2000, 0])
    some("Any cases to add?", [2200, 0])
    sf("SF: add cases", "POST", "/composite/sobjects", body, [2400, -120])
    code("Cases accepted?", SF_CHECK, [2600, -120])
    sf("SF: read cases", "GET", "/query", None, [2800, 0], "q_cases")
    code("Links for the dashboard", SF_LINKS, [3000, 0])
    wf.chain("Run once", "Config", "Lab records", "SF: which accounts exist?", "Missing accounts", "Any accounts to add?", "SF: add accounts", "Accounts accepted?",
             "SF: read accounts", "SF: which cases exist?", "Missing cases", "Any cases to add?", "SF: add cases", "Cases accepted?", "SF: read cases", "Links for the dashboard")
    wf.wire("Any accounts to add?", "SF: read accounts", 1)
    wf.wire("Any cases to add?", "SF: read cases", 1)
    return wf


def error_handler():
    wf = WF("05", "05 Error handler", ["triage"])
    wf.add("On workflow error", "n8n-nodes-base.errorTrigger", 1, {}, [0, 0])
    config_node(wf, [440, 0])
    wf.add("Slack: alert ops", "n8n-nodes-base.slack", 2.7, {
        "resource": "message", "operation": "post", "select": "channel",
        "channelId": {"__rl": True, "mode": "id", "value": "={{ $('Config').first().json.ops_channel }}"},
        "text": "=Workflow *{{ $('On workflow error').item.json.workflow.name }}* failed at node {{ $('On workflow error').item.json.execution.lastNodeExecuted }}: {{ String($('On workflow error').item.json.execution.error.message || '').slice(0, 300) }}. Execution: {{ $('On workflow error').item.json.execution.url }}",
        "otherOptions": {"includeLinkToWorkflow": False}}, [660, 0], "slack")
    n = svc(wf, "Service: record failure", "POST", "/v1/workflow-errors",
            "={{ JSON.stringify({workflow: String($json.workflow.name), node: String($json.execution?.lastNodeExecuted || ''), "
            "message: String($json.execution?.error?.message || $json.trigger?.error?.message || '').slice(0, 2000)}) }}", [220, 0],
            onError="continueRegularOutput")            # first, and never in the way: the Slack alert may fail too
    next(x for x in wf.nodes if x["name"] == n)["parameters"]["url"] = "=http://triage:8080/v1/workflow-errors"   # runs before Config
    wf.chain("On workflow error", n, "Config", "Slack: alert ops")
    return wf


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for fname, wf, err in (("01-intake.json", intake(), True), ("02-approval.json", approval(), True),
                           ("03-run-actions.json", run_actions(), True), ("04-escalations.json", escalations(), True),
                           ("05-error-handler.json", error_handler(), False),
                           ("06-ask-the-data.json", ask_the_data(), True),
                           ("07-ops-alert.json", ops_alert(), True),
                           ("08-daily-brief.json", daily_brief(), True),
                           ("09-salesforce-lab-data.json", salesforce_seed(), False)):
        data = wf.dump(err)
        names = {n["name"] for n in data["nodes"]}
        bad = [(s, t["node"]) for s, v in data["connections"].items() for out in v["main"] for t in out
               if s not in names or t["node"] not in names]
        assert not bad, (fname, bad)
        (OUT / fname).write_text(json.dumps(data, indent=2, ensure_ascii=False))
        print(f"{fname}: {len(data['nodes'])} nodes")
