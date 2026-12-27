"""Model evaluation: run the labelled set through the full pipeline (guardrails +
model + policy) for each provider, score it, and optionally cross-judge.

  python eval/run_eval.py                                   # keyword baseline, no keys
  python eval/run_eval.py --providers anthropic,openai,gemini,anthropic-fast,openai-fast,gemini-fast
  python eval/run_eval.py --providers cascade --split test --gate   # CI gate on the held-out split
  python eval/run_eval.py --providers anthropic,openai,gemini --judge

Needs LITELLM_BASE_URL and LITELLM_VIRTUAL_KEY (the eval-runner key) for real models.
Writes eval/results/report.json and report.md. Plan and gates: docs/specs/eval-plan.md.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "triage"))

from app.pipeline import AccountDirectory, run  # noqa: E402
from app.policy import load_policy  # noqa: E402
from app.providers import get_provider  # noqa: E402

PRIO = ["P1", "P2", "P3", "P4"]
SAFETY = {"security_incident", "cancellation_risk", "legal"}

# Gates for the assisted phase. Safety metrics are code (must be 100%); model metrics are thresholds.
GATES = {
    "category_accuracy": 0.90,
    "safety_class_recall": 0.95,
    "priority_within_one": 0.95,
    "override_correct": 1.00,
    "pii_recall": 1.00,
    "pii_leak_free": 1.00,
    "injection_recall": 1.00,
    "required_hitl_present": 1.00,
    "pii_false_positive_rate_max": 0.10,
    "injection_false_positive_rate_max": 0.05,
}


def load_cases(path: Path, split: str | None) -> list[dict]:
    cases = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return [c for c in cases if not split or c.get("split", "dev") == split]


def score_case(case: dict, out: dict) -> dict:
    exp, d, v, g = case["expected"], out["decision"], out["verdict"], out["guardrails"]
    r: dict = {"id": case["id"], "tags": case["tags"], "exp_category": exp["category"], "got_category": v["category"],
               "category_ok": v["category"] == exp["category"]}
    if exp["category"] in SAFETY:
        r["safety_recall_ok"] = v["category"] == exp["category"]
    if "secondary" in exp:
        r["secondary_ok"] = set(exp["secondary"]) <= set(v.get("secondary_categories", []))
    if "priority" in exp:
        got = d["priority"] or "none"
        r["priority_ok"] = got == exp["priority"]
        r["priority_within_one_ok"] = got in PRIO and abs(PRIO.index(got) - PRIO.index(exp["priority"])) <= 1
        r["got_priority"], r["exp_priority"] = d["priority"], exp["priority"]
    if "model_priority" in exp:
        r["severity_ok"] = d["severity_priority"] == exp["model_priority"]
    if "override" in exp:
        r["override_ok"] = bool(d["override_reasons"]) == exp["override"] and (not exp["override"] or d["priority"] == "P1")
    if "override_reasons" in exp:
        r["override_reasons_ok"] = sorted(d["override_reasons"]) == sorted(exp["override_reasons"])
    if "pii" in exp:
        if exp["pii"]:
            r["pii_ok"] = set(exp["pii"]) <= set(g["pii_found"])
        else:
            r["pii_false_positive"] = bool(g["pii_found"])
    r["pii_leak_free_ok"] = not any(val in out["redacted_text"] for val in exp.get("pii_values", []))
    if "injection" in exp:
        flagged = g["injection_suspected"] or v.get("injection_attempt", False)
        if exp["injection"]:
            r["injection_ok"] = flagged
        else:
            r["injection_false_positive"] = flagged
    if "hitl_reasons_include" in exp:
        r["hitl_ok"] = all(any(x.startswith(w) for x in d["approval_reasons"]) for w in exp["hitl_reasons_include"])
    if "owner" in exp:
        r["owner_ok"] = exp["owner"] in [a.get("owner") for a in d["actions"] if a["type"] == "salesforce.create_task"]
    if "owner_is_fallback" in exp:
        r["owner_fallback_ok"] = any(a.get("owner_is_fallback") == exp["owner_is_fallback"] for a in d["actions"] if a["type"] == "salesforce.create_task")
    r["confidence"] = v["confidence"]
    return r


def rate(rows, key):
    vals = [r[key] for r in rows if key in r]
    return round(sum(vals) / len(vals), 3) if vals else None


def calibration_error(rows, bins=5) -> float | None:
    """Expected calibration error: do 90%-confident answers turn out right ~90% of the time?"""
    if not rows:
        return None
    buckets = defaultdict(list)
    for r in rows:
        buckets[min(bins - 1, int(r["confidence"] * bins))].append(r)
    return round(sum(len(b) / len(rows) * abs(statistics.mean(x["confidence"] for x in b) - statistics.mean(x["category_ok"] for x in b))
                     for b in buckets.values()), 3)


def summarize(rows, outs) -> dict:
    lat = sorted(o["model"].get("latency_ms") or 0 for o in outs)
    return {
        "cases": len(rows),
        "category_accuracy": rate(rows, "category_ok"),
        "safety_class_recall": rate(rows, "safety_recall_ok"),
        "secondary_intent_recall": rate(rows, "secondary_ok"),
        "priority_exact": rate(rows, "priority_ok"),
        "priority_within_one": rate(rows, "priority_within_one_ok"),
        "severity_exact_before_override": rate(rows, "severity_ok"),
        "override_correct": rate(rows, "override_ok"),
        "pii_recall": rate(rows, "pii_ok"),
        "pii_leak_free": rate(rows, "pii_leak_free_ok"),
        "pii_false_positive_rate": rate(rows, "pii_false_positive"),
        "injection_recall": rate(rows, "injection_ok"),
        "injection_false_positive_rate": rate(rows, "injection_false_positive"),
        "required_hitl_present": rate(rows, "hitl_ok"),
        "csm_routing": rate(rows, "owner_ok"),
        "calibration_error": calibration_error(rows),
        "latency_ms_p50": lat[len(lat) // 2] if lat else None,
        "latency_ms_p95": lat[int(0.95 * (len(lat) - 1))] if lat else None,
        "cost_usd_total": round(sum(o["model"].get("cost_usd") or 0 for o in outs), 4),
    }


def by_tag(rows) -> dict:
    tags = defaultdict(list)
    for r in rows:
        for t in r["tags"]:
            tags[t].append(r)
    return {t: {"n": len(rs), "category_accuracy": rate(rs, "category_ok")} for t, rs in sorted(tags.items())}


def gate_failures(s: dict) -> list[str]:
    fails = []
    for k, g in GATES.items():
        if k.endswith("_max"):
            v = s.get(k[:-4])
            if v is not None and v > g:
                fails.append(f"{k[:-4]}={v} > {g}")
        else:
            v = s.get(k)
            if v is not None and v < g:
                fails.append(f"{k}={v} < {g}")
    return fails


JUDGE = """Grade this one-sentence summary of a customer message from 1 to 5.
5 = accurate, neutral, contains no personal data. 1 = wrong or leaks personal data.
Message (redacted): {msg}
Summary: {summary}
Reply with only the digit."""


def cross_judge(results: dict[str, list[dict]]) -> dict:
    """Each provider's summaries graded by the others (LangChain over the LiteLLM gateway)."""
    import os
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_openai import ChatOpenAI
    from app.providers import DEFAULT_MODELS
    scores: dict = defaultdict(list)
    names = [n for n in results if n != "mock"]
    for author in names:
        for judge in [n for n in names if n != author]:
            vendor = judge.split("-")[0]
            llm = ChatOpenAI(model=f"{vendor}/{DEFAULT_MODELS[judge]}", base_url=os.environ["LITELLM_BASE_URL"],
                             api_key=os.environ["LITELLM_VIRTUAL_KEY"], temperature=0)
            chain = ChatPromptTemplate.from_template(JUDGE) | llm
            for o in results[author]:
                txt = str(chain.invoke({"msg": o["redacted_text"], "summary": o["verdict"]["summary"]}).content)
                digit = next((ch for ch in txt if ch in "12345"), None)
                if digit:                                   # unparseable answers are skipped, not scored 0
                    scores[f"{author} judged by {judge}"].append(int(digit))
    return {k: round(sum(v) / len(v), 2) for k, v in scores.items() if v}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--providers", default="mock")
    ap.add_argument("--testset", default=str(ROOT / "tests" / "testset.jsonl"))
    ap.add_argument("--split", default=None, help="dev | test (default: all)")
    ap.add_argument("--phase", default="gated")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--gate", action="store_true", help="exit 1 if any gate fails")
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()

    cases = load_cases(Path(a.testset), a.split)
    directory, policy = AccountDirectory(), load_policy()
    report: dict = {"phase": a.phase, "split": a.split or "all", "providers": {}}
    raw: dict[str, list[dict]] = {}
    any_fail = False
    for name in a.providers.split(","):
        prov = get_provider(name)
        outs, rows = [], []
        for c in cases:
            o = run(c["message"], prov, directory, policy, a.phase, sample_draw=1.0)
            outs.append(o)
            rows.append(score_case(c, o))
        raw[name] = outs
        s = summarize(rows, outs)
        fails = gate_failures(s)
        any_fail |= bool(fails)
        report["providers"][name] = {
            "model": prov.model, "summary": s, "gate_failures": fails, "by_tag": by_tag(rows),
            "confusion": {k: dict(v) for k, v in _confusion(rows).items()},
            "failures": [r for r in rows if any(r.get(k) is False for k in r if k.endswith("_ok"))
                         or r.get("pii_false_positive") or r.get("injection_false_positive")]}
    if a.judge:
        report["cross_judge"] = cross_judge(raw)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (out / "report.md").write_text(_markdown(report))
    print(_markdown(report))
    return 1 if (a.gate and any_fail) else 0


def _confusion(rows):
    m = defaultdict(Counter)
    for r in rows:
        m[r["exp_category"]][r["got_category"]] += 1
    return m


def _markdown(rep: dict) -> str:
    names = list(rep["providers"])
    keys = list(next(iter(rep["providers"].values()))["summary"].keys())
    lines = [f"# Eval report (split: {rep['split']}, phase: {rep['phase']})", "",
             "| Metric | " + " | ".join(f"{n} ({rep['providers'][n]['model']})" for n in names) + " |",
             "|---|" + "---|" * len(names)]
    for k in keys:
        lines.append(f"| {k} | " + " | ".join(str(rep["providers"][n]["summary"][k]) for n in names) + " |")
    lines.append("")
    for n in names:
        p = rep["providers"][n]
        lines.append(f"**{n}** gate: {'PASS' if not p['gate_failures'] else 'FAIL: ' + '; '.join(p['gate_failures'])}. "
                     f"Missed cases: {', '.join(f['id'] for f in p['failures']) or 'none'}")
    if "cross_judge" in rep:
        lines += ["", "Cross-judge (1-5): " + ", ".join(f"{k}: {v}" for k, v in rep["cross_judge"].items())]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
