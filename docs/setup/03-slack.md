# 3. Slack (Free plan)

**What Free changes:** customers from other companies cannot join your channels
(Slack Connect needs Pro), history older than 90 days is hidden, and you can install
at most 10 apps. So the intake channel on Free is internal: staff paste or forward
customer messages into it, and email remains the main customer channel. See
docs/free-tier-limits.md.

## Channels to create
| Channel | Type | Purpose |
|---|---|---|
| `#customer-requests` | Public | Intake: the bot reads every new top-level message |
| `#triage-approvals` | Public (or private) | Approval cards; only approvers act |
| `#support-escalations` | Public | Notices of new bugs |
| `#triage-ops` | Public | Workflow errors, failed actions |
| `#security-private` | Private | Security report details (never in Jira on Free) |

## Create the app
1. api.slack.com/apps > **Create New App** > **From a manifest** > pick your workspace > paste `docs/setup/slack-app-manifest.yaml`.
2. Leave the two request URLs as placeholders for now; Slack warns that they are not verified. You fill them in during step 6.
3. **Install to Workspace** > Allow. Copy the **Bot User OAuth Token** (`xoxb-...`) and, under Basic Information, the **Signing Secret**. Store both in your secrets store (not in a file).
4. In each channel above: `/invite @triage-bot`.

## Ids to collect
- Channel ids: open the channel > channel name > bottom of the About tab. Put them in the n8n Config node (step 6): `intake_channel`, `approvals_channel`, `ops_channel`; and in `config/policy.yaml` routing if you renamed channels.
- Member ids of approvers, CSMs and supervisors: profile > three dots > **Copy member ID**. Approvers go in `APPROVER_SLACK_IDS`; CSMs and supervisors go in Salesforce `Slack_User_Id__c` (or `data/accounts.json` for local tests).
- Your company's email domains go in `INTERNAL_DOMAINS`: messages posted by staff are treated as relayed, not as verified customer messages.

## In n8n (step 6)
Credential **Slack triage bot** (type Slack API): Access Token = the `xoxb-` token; **Signature Secret** = the Signing Secret (without it, approval clicks don't resume the workflow).

## Check
Post "test" in `#customer-requests`. In n8n > Executions, workflow 01 should run once. In the shadow phase nothing is posted back.
