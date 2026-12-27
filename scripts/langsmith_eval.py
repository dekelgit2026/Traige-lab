"""Run the triage test set as a LangSmith experiment: one score per case, comparable across versions.

    python scripts/langsmith_eval.py --local                 # no account needed: scores print here
    python scripts/langsmith_eval.py                          # mock model, free; results appear in LangSmith
    python scripts/langsmith_eval.py --providers cascade --limit 10   # real model, costs tokens (needs the llm profile)
    python scripts/langsmith_eval.py --suite ask              # the "Ask the data" question set (tests/ask_questions.jsonl)

The test messages are synthetic (see tests/testset.jsonl), so uploading them is fine. Real customer text never goes
to LangSmith: the triage service sends only redacted text (services/triage/app/tracing.py).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "triage"))
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "services" / "sources"))

from run_eval import load_cases, score_case, summarize  # noqa: E402


def load_langsmith_env(path: Path) -> None:
    """Take the LANGSMITH_ settings from .env when this shell does not have them. Nothing is printed."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        value = value.split(" #")[0].strip()
        if sep and value and key.startswith("LANGSMITH_") and key != "LANGSMITH_TRACING" and not os.getenv(key):
            os.environ[key] = value


DATASET = os.getenv("LANGSMITH_DATASET", "triage-lab-testset")


def make_target(provider_name: str):
    from app.pipeline import AccountDirectory, run
    from app.policy import load_policy
    from app.providers import get_provider
    provider, directory, policy = get_provider(provider_name), AccountDirectory(), load_policy()

    def target(inputs: dict) -> dict:
        out = run(inputs["message"], provider, directory, policy, "gated", sample_draw=1.0)
        out.pop("_pii_tokens", None)                       # never leaves the process
        return out
    return target


def scores(outputs: dict, reference_outputs: dict) -> dict:
    """Every check score_case knows for this case, as one 0/1 score each."""
    row = score_case({"id": "", "tags": [], "expected": reference_outputs["expected"]}, outputs)
    keys = [k for k, v in row.items() if k.endswith("_ok") and isinstance(v, bool)]
    return {"results": [{"key": k.removesuffix("_ok"), "score": int(row[k])} for k in keys]}


def ensure_dataset(client, cases: list[dict]) -> None:
    if client.has_dataset(dataset_name=DATASET):
        return
    ds = client.create_dataset(DATASET, description="Triage lab golden cases with expected outcomes")
    client.create_examples(dataset_id=ds.id, examples=[
        {"inputs": {"message": c["message"]}, "outputs": {"expected": c["expected"]},
         "metadata": {"case": c["id"], "tags": c["tags"], "split": c.get("split", "dev")}} for c in cases])
    print(f"Created dataset {DATASET!r} with {len(cases)} cases")


ASK_DATASET = os.getenv("LANGSMITH_ASK_DATASET", "triage-lab-ask")


def run_ask(a) -> int:
    """Score which question type the ask bot picks for each question. Counting is code and is covered by pytest."""
    import json

    import ticketsrc as T
    from app.ask_router import make_router
    from ticketsrc import adapters
    from ticketsrc.ask import answer
    rows = [json.loads(l) for l in (ROOT / "tests" / "ask_questions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if a.limit:
        rows = rows[: a.limit]
    d = T.Directory.load()
    tickets, router = T.load_all(d), make_router()          # router is None (keywords only) unless ASK_ROUTER=model

    def target(inputs: dict) -> dict:
        r = answer(inputs["question"], tickets, d.accounts, adapters.default_as_of(), router=router)
        return {"intent": r["intent"]}

    def intent_match(outputs: dict, reference_outputs: dict) -> dict:
        return {"results": [{"key": "intent_match", "score": int(outputs["intent"] == reference_outputs["intent"])}]}

    if a.local or not os.getenv("LANGSMITH_API_KEY"):
        ok = 0
        for r in rows:
            got = target({"question": r["q"]})["intent"]
            ok += got == r["intent"]
            print(f"{'ok  ' if got == r['intent'] else 'FAIL'} {r['q'][:58]:<58} {r['intent']:<16} -> {got}")
        print(f"\n{len(rows)} questions | intent accuracy {ok / len(rows):.2f} | router: {'model' if router else 'keywords'}")
        return 0

    import langsmith
    os.environ["LANGSMITH_TRACING"] = "true"
    client = langsmith.Client()
    if not client.has_dataset(dataset_name=ASK_DATASET):
        ds = client.create_dataset(ASK_DATASET, description="Questions for the Ask the data bot, with the expected question type")
        client.create_examples(dataset_id=ds.id, examples=[
            {"inputs": {"question": r["q"]}, "outputs": {"intent": r["intent"]}, "metadata": {"note": r.get("note", "")}} for r in rows])
        print(f"Created dataset {ASK_DATASET!r} with {len(rows)} questions")
    else:                                                   # questions added to the file since then
        have = {e.inputs["question"] for e in client.list_examples(dataset_name=ASK_DATASET)}
        new = [r for r in rows if r["q"] not in have]
        if new:
            client.create_examples(dataset_name=ASK_DATASET, examples=[
                {"inputs": {"question": r["q"]}, "outputs": {"intent": r["intent"]}, "metadata": {"note": r.get("note", "")}} for r in new])
            print(f"Added {len(new)} new questions to {ASK_DATASET!r}")
    res = langsmith.evaluate(target, data=ASK_DATASET, evaluators=[intent_match],
                             experiment_prefix=f"{a.prefix}-ask-{'model' if router else 'keywords'}",
                             metadata={"router": "model" if router else "keywords", "commit": os.getenv("GIT_COMMIT", "dev")}, client=client)
    print("Experiment:", getattr(res, "experiment_name", "(see LangSmith)"))
    return 0


def blocked() -> bool:
    """True when Windows refuses to load LangSmith (Smart App Control does this to very new packages). Says so."""
    try:
        import langsmith  # noqa: F401
        from langsmith import evaluate  # noqa: F401
    except ImportError as exc:
        print(f"LangSmith cannot load on this computer ({exc}).\nScoring here instead: the scores are the same. "
              "Leave Windows' protection on; a lab environment made with Python 3.13 may avoid this.\n")
        return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["triage", "ask"], default="triage")
    ap.add_argument("--providers", default="mock")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases (0 = all)")
    ap.add_argument("--local", action="store_true", help="score here, send nothing to LangSmith")
    ap.add_argument("--prefix", default="triage")
    a = ap.parse_args()
    if not a.local:
        load_langsmith_env(ROOT / ".env")
        a.local = blocked()
    if a.suite == "ask":
        return run_ask(a)
    cases = load_cases(ROOT / "tests" / "testset.jsonl", None)
    if a.limit:
        cases = cases[: a.limit]
    target = make_target(a.providers)

    if a.local or not os.getenv("LANGSMITH_API_KEY"):
        if not a.local:
            print("No LANGSMITH_API_KEY in this shell or .env: scoring locally. Set it to see the experiment in LangSmith.\n")
        rows, outs = [], []
        for c in cases:
            o = target({"message": c["message"]})
            outs.append(o)
            rows.append(score_case(c, o))
        for r in rows:
            bad = [k for k, v in r.items() if k.endswith("_ok") and v is False]
            print(f"{'FAIL' if bad else 'ok  '} {r['id']:<8} {r['exp_category']:<22} -> {r['got_category']:<22} {' '.join(bad)}")
        s = summarize(rows, outs)
        print(f"\n{len(rows)} cases | category accuracy {s['category_accuracy']} | priority within one {s['priority_within_one']}")
        return 0

    import langsmith
    os.environ["LANGSMITH_TRACING"] = "true"
    client = langsmith.Client()
    ensure_dataset(client, load_cases(ROOT / "tests" / "testset.jsonl", None))
    res = langsmith.evaluate(
        target, data=DATASET if not a.limit else client.list_examples(dataset_name=DATASET, limit=a.limit),
        evaluators=[scores], experiment_prefix=f"{a.prefix}-{a.providers}",
        metadata={"provider": a.providers, "commit": os.getenv("GIT_COMMIT", "dev")}, client=client)
    print("Experiment:", getattr(res, "experiment_name", "(see LangSmith)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
