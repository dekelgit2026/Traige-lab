# 2. Claude, OpenAI and Gemini keys, and the three-model eval

## The short way: one command

### Where a model pays off

| Job | Rules today | Would a model help? |
|---|---|---|
| Triage: what kind of message is it, and how bad? | 25% right; 0 of the 8 risky ones (security, cancelling, legal) caught | Yes, this matters most: it is about quality |
| Ask bot: what is the question about? | about 1 in 5 right | Yes: it only picks the question type, code still counts |
| Grouping tickets about one problem | F1 99% on the invented data | Not on this data. Real tickets are messier, so measure again |
| Counting, churn score, response targets, ranking | Code | No. It must be exact, explainable and the same every time |

The sets are small (24 each) and hand-written, so they show where to spend effort. They do not choose a vendor.

## Get the keys
| Provider | Where | Before using real customer text |
|---|---|---|
| Anthropic (Claude) | console.anthropic.com > API keys | Data retention settings and DPA on the account |
| OpenAI (ChatGPT models) | platform.openai.com > API keys (project key, not a user key) | Zero-retention request and DPA |
| Google (Gemini) | aistudio.google.com > API key, or Vertex AI for production | Use a paid tier: free-tier Gemini traffic may be used to improve Google's products |

Set a monthly spend limit on each provider account as a second safety net (the gateway budget is the first).

## Store them
Doppler:
```bash
doppler setup --project triage --config dev
doppler secrets set ANTHROPIC_API_KEY=... OPENAI_API_KEY=... GEMINI_API_KEY=... LITELLM_MASTER_KEY=$(openssl rand -hex 32)
```
1Password: put them in vault `triage-dev` and reference them in an `.env.tpl` as `op://triage-dev/anthropic/credential`.

## Start the gateway and mint the narrow keys
```bash
doppler run -- docker compose --profile llm up -d litellm
doppler run -- ./scripts/mint_virtual_keys.sh
# prints LITELLM_VIRTUAL_KEY (service, $50/30 days) and LITELLM_EVAL_KEY (eval, $30/30 days)
doppler secrets set LITELLM_VIRTUAL_KEY=... LITELLM_EVAL_KEY=... LITELLM_BASE_URL=http://litellm:4000
```
For the eval run from your laptop (outside Docker) use `LITELLM_BASE_URL=http://localhost:4000`.

## Run the eval
```bash
doppler run -- python eval/run_eval.py \
  --providers anthropic,openai,gemini,anthropic-fast,openai-fast,gemini-fast,cascade
doppler run -- python eval/run_eval.py --providers anthropic,openai,gemini --judge
```
Results: `eval/results/report.md` (gates per model, misses, cost, latency) and `report.json` (loaded by the console's Eval view after `python scripts/build_console.py`).

On the 46 synthetic cases this costs under $1. Treat the result as a smoke test: the model choice comes from the real labelled set (docs/specs/eval-plan.md).

## Switch the service to a real model
`.env` / Doppler: `PRIMARY_PROVIDER=cascade`, `CASCADE_VENDOR=anthropic` (or `openai`, `gemini`), then `docker compose up -d triage`. With `APP_ENV=production` the keyword model is refused.

## Model ids
Checked on each provider's pricing page on Dec 22, 2026: `claude-sonnet-5-6`, `claude-haiku-5-5`, `gpt-6.2-sol`, `gpt-6.1-terra`, `gemini-3.1-pro-preview`, `gemini-3.5-flash`. Override any of them with the `*_MODEL` variables; update `config/litellm.config.yaml` to match.
