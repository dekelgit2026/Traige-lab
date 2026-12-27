# 10. Ask the data in Slack

Type a question in Slack and get a counted answer in the thread:

> @ask-bot what should we do today?
> @ask-bot how many tickets are open?
> @ask-bot how many were resolved in the past 24 hours?
> @ask-bot how many low, medium and high priority tickets do we have?
> @ask-bot which accounts are at risk of churning?
> @ask-bot which release caused the most bugs?
> @ask-bot list the open P2 tickets for Atlas Manufacturing
> @ask-bot what is the status of SUP-105?
> @ask-bot what is the average resolution time in the last 30 days?
> @ask-bot which part of the product has the most open tickets?

**How it works.** The question goes to the triage service (`POST /v1/ask`). It matches the question to one of a few read-only intents and counts the answer from the unified tickets, including the live feed if one is running. No model counts anything, nothing is written, and the same question gives the same answer. Anything it does not understand gets the list of questions it can answer. Ticket text in an answer is escaped before it reaches Slack.

**Why a second Slack app.** A Slack app has one Events URL and the triage bot's is used by intake. The "Ask the data" app can only read mentions and post replies: no channel history, no DMs, no emails.

## Set up (about 10 minutes, after the public tunnel from guide 06/08 exists)
1. api.slack.com/apps > Create New App > From a manifest > paste `docs/setup/slack-ask-app-manifest.yaml`. Install it, then copy the **Bot User OAuth Token** and the **Signing Secret**.
2. n8n > Credentials > Slack API, named exactly `Slack ask bot`: the token and the signing secret.
3. Import `n8n/workflows/06-ask-the-data.json`. Attach the credentials (`Slack ask bot`, `Triage service token`) and fix the error workflow setting, as in guide 06.
4. In the app's Event Subscriptions, paste the request URL. It is your public address plus `/webhook/57a03051-e594-5312-b2b2-e9579a0c2da6/webhook`. That id is fixed in the workflow (`webhookId`), so the URL has no spaces or colons; without a `webhookId` n8n registers a path that no URL can reach and Slack gets a 404. Slack shows *Verified* once workflow 06 is active. Check that `app_mention` is listed under *Subscribe to bot events*.
5. Create a channel such as `#ask-the-data`, run `/invite @ask-bot`, activate workflow 06 and ask a question.

Use a channel of its own. Anything typed in the intake channel is triaged as a customer request once intake is active.

## Rebuild the service
The running container predates this endpoint: `docker compose up -d --build triage`. The compose file passes `LIVE_DIR` so that answers follow `scripts/simulate_events.py`.

## Public address while you test (quick tunnel)
Slack must reach n8n from the internet. In a terminal that stays open:

    python scripts/start_tunnel.py

It opens a free Cloudflare address, writes it to `.env`, restarts n8n and prints the full request URL. Paste that into the Slack app under **Event Subscriptions > Request URL** and save. Needs `cloudflared`, on the PATH or in a `tools` folder next to the project.

**If the bot goes silent, this is the first thing to check.** Free addresses are temporary: Cloudflare can remove one at any time, and every start gives a new one. Run the script again and paste the new URL. Close it when you are done, because it also exposes your n8n login page. For something permanent use a named tunnel or hosted n8n (guide 08).

## The daily brief (workflow 08)
`08 Daily brief` posts the five most important actions to the channel in its *Config* node (`ops_channel`) at 09:00 on weekdays, in n8n's time zone. It arrives switched off. Press **Execute workflow** to try it, then activate it if you like it. The ask bot must be a member of that channel. It needs no tunnel, because it only sends.
