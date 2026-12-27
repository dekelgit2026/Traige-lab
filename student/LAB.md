# The lab: one view of every customer ticket

A company tracks customer problems in three systems: Salesforce, Jira and a helpdesk. Nobody sees one customer
across all three. In 85 minutes you connect the three, build one shared dashboard, and plug it into real tools.

**Set up from the first pack (before December 27)?** Run the class update first: extract its zip inside this folder, then
`python Triage-Lab-Class-Update/update_lab.py`. Without it, the Docker part of the lab cannot start.

All data is invented. Work in this folder, with your virtual environment switched on (your prompt shows `(.venv)`).

| Step | Minutes | You are done when |
|---|---|---|
| 1 Connect | 10 | `/mcp` lists three servers, and Claude answered one question from each |
| 2 Build | 35 | All three systems are on your dashboard, and at least one customer has a flag with a reason |
| 3 Plug in | 20 | A ticket brief is in your Slack, and one ticket on your dashboard opens your Jira |
| 4 Trace and score | 15 | You found your brief as a trace, and your test set has a score |
| 5 Share | 5 | Two students show their dashboard |

Behind? Finish the step's first half and move on. Step 2 matters most.

---

## 1. Connect (10 min)
```
docker compose up -d
python scripts/connect_mcp.py
```
First start on this computer? Docker Desktop then asks **"Docker wants to access ... Do you want to share it?"**, once for each folder it needs. Choose **Yes** each time.
The pop-up can hide behind other windows, and until you answer, the terminal looks frozen.

You should see `[OK]` three times: 116, 103 and 89 tickets. Open this folder in Claude Code, approve the three
servers, type `/mcp`, and paste:

> Use the three ticket servers. For each one, tell me how many tickets are open, and show me one ticket exactly as that system stores it. How does each system say which customer it belongs to?

## 2. Build (35 min)
```
python scripts/my_dashboard.py
```
Open `gui/my-dashboard.html`. It works, but shows only Salesforce. Now paste these one at a time, and look at the page after each:

> **A.** Read scripts/my_dashboard.py. Fill in from_jira, then from_helpdesk. Match customers the way each system allows. Run it and tell me how many tickets could not be matched to a customer.

> **B.** Write churn_flag as a rule with reasons. Suggest three signals from this data, ask me which ones to use, and never let a model decide.

Nobody flagged? Loosen the rule: one strong sign can be enough. Look for the same problem coming back several times.

> **C.** Improve the page for [a support lead / an executive / an engineer]. Put the most urgent customer first, and let me filter by system and priority.

Extra: *"Group tickets that describe the same problem in different words, across the three systems. Show me the groups before you add them."*

Check it reacts to new data: `python scripts/simulate_events.py --step`, then run your dashboard again. `--reset` goes back.

## 3. Plug in (20 min)
**Slack**
1. Go to https://api.slack.com/apps, choose **Create New App**, then **From a manifest**. Paste `docs/slack-brief-app-manifest.yaml` and install the app.
2. In your `ask-the-data` channel, type `/invite @ticket-brief`.
3. Open the channel's details and copy the **Channel ID** at the bottom. It starts with `C`.

**n8n**
1. Open http://localhost:5678 and create the owner account. It lives only on your computer.
2. Add two credentials, named exactly like this:
   - `Slack ask bot`, type **Slack API**. Access token: the **Bot User OAuth Token** from your Slack app (OAuth & Permissions).
   - `Triage service token`, type **Header Auth**. Name: `Authorization`. Value: `Bearer `, then the value of `TRIAGE_SERVICE_TOKEN` in your `.env`.
3. Create a workflow, choose **Import from file**, and pick `n8n/workflows/08-daily-brief.json`.
4. In the **Config** node, set `ops_channel` to your channel ID. Open the two nodes that need a credential, and pick yours.
5. Press **Execute workflow**. The five most urgent actions appear in Slack.

**Jira**
1. Create one bug in your own Jira, from the most urgent ticket on your dashboard.
2. Create `gui/my-links.json` with the ticket's id and your bug's address, and run the dashboard again:
   ```
   {"SUP-203": "https://yourname.atlassian.net/browse/SUP-1"}
   ```

## 4. Trace and score (15 min)
1. In `.env`, set `LANGSMITH_TRACING=true` and type your key after `LANGSMITH_API_KEY=`. Never paste the key into a chat.
   Is your LangSmith account in Europe? Also set `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com`.
2. In LangSmith, create an agent called `triage-lab` (**Connect an existing agent**).
3. Run `docker compose up -d triage`, then press **Execute workflow** in n8n again.
4. Open LangSmith and find the trace called `action_queue`. That is your Slack message, from the inside.
5. See what else is there. Run `python scripts/my_dashboard.py` again: each question to a ticket server is a trace, such as
   `jira.search_tickets`. Then fail on purpose: open http://localhost:8080/v1/requests without a token. In a few seconds a red
   `request_failed` trace appears. Which failures could still happen without leaving a trace?
6. Score the test set:
   ```
   python scripts/langsmith_eval.py
   ```
   It uses a free practice model, so there is no cost. Which three cases have the wrong category, and what do they have in common?

## 5. Share (5 min)
Show your dashboard, and one thing it shows that no single system does. To find it, ask Claude:

> Run my churn_flag rule on each system alone, then on all three together. Which customers does it flag each time?

---

## At home
- Targets, alerts and finding a fault: `docs/homework-observability.md`.
- Write your own MCP server: `docs/build-your-own-mcp.md`.
- Ask questions in Slack and get answers: `docs/setup/10-ask-the-data.md`. It needs a public address for your computer, so we show it in class.
