"""The simulated live feed (scripts/simulate_events.py): new and changed tickets arrive over time."""
import importlib.util
import json
from pathlib import Path

import pytest

import ticketsrc as T
from ticketsrc import adapters as A
from ticketsrc.mcp_server import Data

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sim(tmp_path):
    spec = importlib.util.spec_from_file_location("simulate_events", ROOT / "scripts" / "simulate_events.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.LIVE = tmp_path / "live"
    return mod


def play_all(sim):
    while sim.play_step():
        pass


def views(live):
    d = T.Directory.load()
    tickets = T.load_all(d, live_dir=live)
    return d, tickets, A.default_as_of(live_dir=live)


def test_tests_run_without_a_feed():
    assert A.live_events() == [] and A.sim_state() is None                  # conftest points LIVE_DIR at nothing


def test_clock_is_the_dataset_date_until_the_feed_moves_it(sim):
    base = A.default_as_of(live_dir=sim.LIVE)
    assert base.isoformat() == "2026-12-22T17:00:00+00:00"                  # not the real date: scores do not drift
    sim.play_step()
    assert A.default_as_of(live_dir=sim.LIVE) > base


def test_new_tickets_are_added_and_changed_ones_replace_the_old(sim):
    play_all(sim)
    _, tickets, _ = views(sim.LIVE)
    assert len(tickets) == 316                                              # 308 + 8 new; updates do not add rows
    by = {t["uid"]: t for t in tickets}
    assert by["jira:SUP-203"]["status"] == "resolved" and by["jira:SUP-203"]["release"]["fix"] == "4.2.2"
    assert by["helpdesk:HD-5088"]["status"] == "resolved"                   # a ticket that was pending in the base data
    assert A.releases(live_dir=sim.LIVE)[-1]["released"] is True


def test_the_story_changes_what_the_views_say(sim):
    d, tickets, as_of = views(sim.LIVE)
    assert T.churn_risk(d.accounts["ACC-001"], tickets, as_of)["level"] == "medium"
    play_all(sim)
    d, tickets, as_of = views(sim.LIVE)
    assert T.churn_risk(d.accounts["ACC-001"], tickets, as_of)["level"] == "high"    # Northwind turns hostile
    lumen = T.churn_risk(d.accounts["ACC-006"], tickets, as_of)
    assert lumen["level"] == "high" and lumen["managed"] is False                     # nobody manages it
    reach = T.ticket_reach(tickets, d.accounts, "jira:SUP-201")
    assert reach["customer_count"] == 5 and reach["open_reports"] == 0                # a fifth customer, all closed by 4.2.2


def test_every_event_is_a_complete_file_in_order(sim):
    play_all(sim)
    files = sorted((sim.LIVE / "incoming").glob("*.json"))
    seqs = [json.loads(f.read_text(encoding="utf-8"))["event"]["seq"] for f in files]
    assert seqs == list(range(1, len(files) + 1)) and not list((sim.LIVE / "incoming").glob("*.tmp"))
    assert all(("record" in json.loads(f.read_text(encoding="utf-8"))) or ("release" in json.loads(f.read_text(encoding="utf-8"))) for f in files)


def test_the_mcp_data_picks_up_new_events_by_itself(sim):
    data = Data(live_dir=sim.LIVE)
    before = len(data.tickets)
    sim.play_step()
    data.refresh()
    assert len(data.tickets) == before + 1 and "helpdesk:HD-6001" in data.native
    sim.play_step()
    data.refresh()
    assert len(data.tickets) == before + 2


def test_the_story_stops_when_it_is_finished(sim):
    play_all(sim)
    assert sim.play_step() is None and sim._state()["next_step"] == len(sim.story())


def test_nothing_is_resolved_after_the_simulated_clock(sim):
    play_all(sim)
    _, tickets, as_of = views(sim.LIVE)
    assert all(t["resolved_at"] is None or t["resolved_at"] <= as_of.isoformat() for t in tickets)
    r = T.ask("how many tickets were resolved in the past 24 hours?", tickets, T.Directory.load().accounts, as_of)
    assert r["data"]["count"] >= 6                                          # SUP-203, SUP-204 and the customer tickets behind them
