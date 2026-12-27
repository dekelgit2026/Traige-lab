"""The ask bot's question set, the new question types, and the optional model router (a model only PICKS the type)."""
import json
from pathlib import Path

import ticketsrc as T
from ticketsrc import adapters as A
from ticketsrc.ask import INTENTS, _intent, answer

ROWS = [json.loads(l) for l in (Path(__file__).parent / "ask_questions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
D = T.Directory.load()
TICKETS = T.load_all(D)
NOW = A.default_as_of()


def norm(q):
    return " ".join(q.lower().split())


def test_every_question_in_the_set_maps_to_its_intent():
    wrong = [(r["q"], _intent(norm(r["q"])), r["intent"]) for r in ROWS if _intent(norm(r["q"])) != r["intent"]]
    assert not wrong, wrong
    assert {r["intent"] for r in ROWS} <= set(INTENTS) | {"thanks"}


def test_known_gap_free_text_without_keywords_needs_a_router():
    q = "who might cancel soon"
    assert _intent(q) == "help"                                   # keywords cannot see this; a model router can
    assert answer(q, TICKETS, D.accounts, NOW, router=lambda _q: "churn")["intent"] == "churn"


def test_router_may_only_pick_a_known_type_and_never_breaks_the_bot():
    base = answer("how many tickets are open?", TICKETS, D.accounts, NOW)
    for bad in ("drop table", None, "", 7):
        assert answer("how many tickets are open?", TICKETS, D.accounts, NOW, router=lambda _q, b=bad: b) == base

    def boom(_q):
        raise RuntimeError("gateway down")
    assert answer("how many tickets are open?", TICKETS, D.accounts, NOW, router=boom) == base


def test_router_choice_changes_the_question_type_but_code_does_the_counting():
    a = answer("anything", TICKETS, D.accounts, NOW, router=lambda _q: "open_count")
    b = answer("how many tickets are open?", TICKETS, D.accounts, NOW)
    assert a["text"] == b["text"] and a["data"] == b["data"]


def test_oldest_and_top_accounts_answers():
    o = answer("what are the oldest open tickets?", TICKETS, D.accounts, NOW)
    assert o["intent"] == "oldest" and 1 <= len(o["data"]["tickets"]) <= 5 and "old" in o["text"]
    open_by_age = sorted((t for t in TICKETS if t["status"] != "resolved"), key=lambda t: t["created_at"])
    assert o["data"]["tickets"][0] == open_by_age[0]["uid"]
    t = answer("which customers have the most open tickets?", TICKETS, D.accounts, NOW)
    assert t["intent"] == "top_accounts" and t["data"]["accounts"] and "open" in t["text"]


def test_router_is_off_without_the_flag_or_a_provider(monkeypatch):
    from app import ask_router
    for k in ("ASK_ROUTER", "LITELLM_BASE_URL", "LITELLM_VIRTUAL_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PRIMARY_PROVIDER", "mock")
    assert ask_router.make_router() is None
    monkeypatch.setenv("ASK_ROUTER", "model")
    assert ask_router.make_router() is None                       # still mock: never calls a model


def test_router_redacts_the_question_before_it_reaches_the_model(monkeypatch):
    from app import ask_router
    monkeypatch.setenv("ASK_ROUTER", "model")
    monkeypatch.setenv("PRIMARY_PROVIDER", "anthropic")
    monkeypatch.setenv("LITELLM_BASE_URL", "http://x")
    monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "k")
    seen = []
    route = ask_router.make_router(complete=lambda model, text: seen.append(text) or "open_count")
    assert route("open tickets for 4111 1111 1111 1111 and bob@gmail.com?") == "open_count"
    assert seen and "4111" not in seen[0] and "bob@gmail.com" not in seen[0]
