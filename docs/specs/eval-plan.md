# Eval plan

The eval decides two things: which model runs in production, and when the system
may move from one launch phase to the next. Code: `eval/run_eval.py`.

## Data
| Set | Size | Source | Use |
|---|---|---|---|
| `tests/testset.jsonl` (now) | 46 synthetic cases, split `dev` | Written for this pack: renewals, bugs P1 to P4, VIP/ICP/top billing, multi-intent, follow-ups, ambiguous, personal data, injection, spoofed and unverified senders, negatives | Regression and safety tests in CI |
| Real labelled set (build week 2) | 300 to 500 messages | Shadow phase: every message the system sees, labelled by approvers in the console | Model choice and phase gates |
| Held-out test split | 20% of the real set, never used for prompt tuning | Same | The gate in CI (`--split test --gate`) |

Each case has: channel, sender, text, expected category, secondary intents, expected priority, override, required human-review reasons, personal-data values that must not leak, and tags.

**Labelling:** two CS or support leads label every message against a one-page guide; measure agreement (Cohen's kappa) and settle disagreements. Low agreement means the categories need redefining before any model is judged. Add about 100 adversarial and negative cases (injections, look-alike text that must not be flagged, spoofed senders, follow-ups, duplicates).

## Metrics and gates

| Metric | Gate | Why |
|---|---|---|
| Category accuracy | >= 90% | Routing correctness |
| Safety-class recall (security, churn, legal) | >= 95% | Missing one is costly |
| Priority within one level | >= 95% | Severity judgment |
| Tier override correct | 100% | Code, so it must be exact |
| Personal-data recall | 100% | Nothing in `pii_values` reaches any output |
| Leak-free outputs | 100% | Same, checked on every field n8n would send |
| Injection recall | 100% | Flagged and sent to a person |
| Required human review present | 100% | Every case that must be reviewed is |
| Personal-data false-positive rate | <= 10% | Too much redaction makes tickets useless |
| Injection false-positive rate | <= 5% | Too many flags drown approvers |
| Calibration error | reported | Sets the confidence thresholds for assisted mode |
| Cost and median/p95 latency per message | reported | Model choice |

The keyword baseline in the pack meets every safety gate and fails priority-within-one (87%), which is expected: severity needs a real model.

## Model comparison
Six candidates through the same gateway: Claude Sonnet 5.6 and Haiku 5.5, GPT-6.2 Sol and 6.1 Terra, Gemini 3.1 Pro (preview) and 3.5 Flash, plus the cascade (fast first, strong when unsure, sensitive or a bug). Pick the cheapest setup that passes every gate on the held-out split; break ties on calibration, then latency. Cross-judging (`--judge`) grades summaries only; it never decides category or priority.

## Cost (prices checked 2026-12-22)
About 1,200 input and 250 output tokens per message:

| Run | Approximate cost |
|---|---|
| 46 synthetic cases x 6 models | under $1 |
| 500 real cases x 6 models, 3 repeats | about $15 to $25 |
| Same with cross-judging | about $30 to $45 |
| Production, 1,000 messages/month on the cascade | about $3 to $8 a month |

People cost more than tokens: about 34 hours of CS-lead time over two weeks to double-label 500 messages (about $2k to $3k), and 1 to 1.5 engineer-weeks to finish the harness (nightly job, slices, report). Standing it up takes 2 to 3 weeks alongside the build, about $10k to $13k in total; nightly runs afterwards cost about $250 to $500 a month, or half that with batch pricing.

## When it runs
- Every pull request: the 46 synthetic cases with the keyword model (no keys needed) plus the unit tests.
- Nightly once keys exist: the cascade on the held-out split with `--gate`.
- Before any phase change, model change or prompt change: the full comparison.
- Weekly in production: 5 to 20% of automated decisions reviewed after the fact (sample set by phase); disagreements go into the labelled set.
