# Homework: would you know if it went wrong tonight?

About an hour. You need step 4 of the lab (tracing on).

## 1. Watch it
Create `OPS.md` with four targets, where you read each one, and who owns it:

```
## Targets
Runs ....... every request traced        read in: LangSmith
Errors ..... under [_]% over 7 days      read in: LangSmith
Latency .... 95% under [_] seconds       read in: LangSmith
Quality .... test-set score at least [_] read in: LangSmith experiments
## Runbook
1 Stop it  2 Open the newest failed trace  3 What changed?  4 Roll back  5 Write it down
## Incidents
```
Look at your LangSmith project first, then choose the numbers.

## 2. Break it, then find out why
Work in pairs. One person breaks the system and says nothing:
```
python scripts/break_it.py list
python scripts/break_it.py apply category
```
The other looks for the cause:
```
python scripts/langsmith_eval.py --local
```
Compare the score with the one from class. Which cases changed? Which step of the system decides that? Then undo it:
```
python scripts/break_it.py restore
```
Write five lines in `OPS.md`: what happened, impact, cause, fix, and what would catch it next time.

## 3. Alert a person (optional)
Workflow `07-ops-alert.json` turns an alert into a Slack message. LangSmith is on the internet, so it can only reach
the n8n on your computer through a public address (`docs/setup/10-ask-the-data.md` shows how to get one). Until then
pressing **Execute workflow** only waits for an alert that never comes.
