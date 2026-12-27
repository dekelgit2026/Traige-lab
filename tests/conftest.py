import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# A live feed from scripts/simulate_events.py must never leak into the tests, which assert on the base dataset.
os.environ["LIVE_DIR"] = str(ROOT / "data" / "_no_feed_in_tests")
os.environ.setdefault("DATABASE_URL", "sqlite://")      # importing the app must not leave a triage.db behind
sys.path.insert(0, str(ROOT / "services" / "triage"))
sys.path.insert(0, str(ROOT / "services" / "sources"))

CASES = [json.loads(l) for l in (ROOT / "tests" / "testset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
CARD = "4111 1111 1111 1111"   # the standard Visa test number, not a real card


class FixedProvider:
    """A 'model' that returns exactly what a test tells it to, to test policy in isolation."""
    name, model = "fixed", "fixed"

    def __init__(self, verdict):
        self.v = verdict

    def classify(self, text, ctx):
        v = {"secondary_categories": [], "confidence": 0.95, "summary": "s", "injection_attempt": False,
             "severity": None, "suggested_priority": None, "renewal": None, "language": "en", **self.v}
        v["_meta"] = {"provider": "fixed", "model_requested": "fixed", "model_answered": "fixed", "cost_usd": 0}
        return v
