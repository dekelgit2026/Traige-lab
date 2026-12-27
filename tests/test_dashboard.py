"""The dashboard template and builder: every tab is wired and the embedded data is valid."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TPL = (ROOT / "gui" / "accounts_template.html").read_text(encoding="utf-8")


def test_every_tab_has_a_section_and_a_renderer():
    tabs = re.findall(r'data-view="(\w+)" role="tab"', TPL)
    assert tabs == ["exec", "act", "ops", "trace", "net", "acct", "arch"]
    for t in tabs:
        assert f'id="v-{t}"' in TPL
    for fn in ("execView", "actView", "opsView", "traceView", "netView", "acctShell", "archView"):
        assert f"function {fn}(" in TPL
    assert "'exec', 'act', 'ops', 'trace', 'net', 'acct', 'arch'" in TPL


def test_the_network_tab_tells_cause_problem_customer():
    for kind in ("cause", "problem", "customer"):
        assert f"kind: '{kind}'" in TPL
    assert "<!--__REFRESH__-->" in TPL and "__DATA__" in TPL


def test_the_builder_embeds_valid_data(tmp_path):
    out = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "build_account_dashboard.py")], capture_output=True, text=True,
                         env={"PYTHONUTF8": "1", "LIVE_DIR": str(tmp_path / "none"), "PATH": ""}, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    html = (ROOT / "gui" / "accounts.html").read_text(encoding="utf-8")
    blob = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1).replace("<\\/", "</"))
    assert len(blob["accounts"]) == 12 and len(blob["tickets"]) == 308 and blob["live"] is None
    assert blob["release_impact"] and blob["reach"] and all(s["kind"] in ("third_party", "root_cause") for s in blob["shared"])


def test_dashboard_and_slack_bot_agree_on_late_tickets(tmp_path):
    import yaml
    import ticketsrc as T
    from app.policy import tier_matches
    from ticketsrc import adapters as A
    subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "build_account_dashboard.py")], check=True, capture_output=True,
                   env={"PYTHONUTF8": "1", "LIVE_DIR": str(tmp_path / "none"), "PATH": ""}, cwd=ROOT)
    html = (ROOT / "gui" / "accounts.html").read_text(encoding="utf-8")
    sla = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1).replace("<\\/", "</"))["sla"]
    policy, d = yaml.safe_load((ROOT / "config" / "policy.yaml").read_text(encoding="utf-8")), T.Directory.load()
    bot = T.ask("which tickets are past their SLA?", T.load_all(d), d.accounts, A.default_as_of(), sla=policy["sla_hours"],
                is_top=lambda a: bool(tier_matches(a, policy)))
    assert len(sla) == bot["data"]["breached"] > 0


def test_every_ticket_can_be_opened_and_no_personal_site_is_built_in():
    html = (ROOT / "gui" / "accounts.html").read_text(encoding="utf-8")
    page = (ROOT / "gui" / "record.html").read_text(encoding="utf-8")
    grab = lambda s: json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S).group(1).replace("<\\/", "</"))  # noqa: E731
    data, native = grab(html), grab(page)
    assert {t["uid"] for t in data["tickets"]} == set(native)
    assert "links.local.json" in (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert not re.search(r"https://[a-z0-9-]+\.(?:atlassian\.net|lightning\.force\.com)", html + page)


def test_the_network_covers_every_open_shared_problem_and_links_to_its_action():
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', (ROOT / "gui" / "accounts.html").read_text(encoding="utf-8"), re.S).group(1).replace("<\\/", "</"))
    acts, seen = {a["id"] for a in data["actions"]}, [u for p in data["problems"] for u in p["tickets"]]
    assert len(seen) == len(set(seen))                                       # a ticket belongs to one problem only
    assert all(p["action"] is None or p["action"] in acts for p in data["problems"])
    paybridge = next(p for p in data["problems"] if p["cause"]["kind"] == "party")
    assert paybridge["cause"]["label"] == "PayBridge" and len(paybridge["accounts"]) == 4


def test_motion_respects_the_reader_and_a_live_reload_stays_quiet():
    assert "prefers-reduced-motion:reduce" in TPL and "prefers-reduced-motion: reduce" in TPL
    assert "quiet = !!D.live" in TPL and "if (!MOTION || quiet) return" in TPL


def test_the_dashboard_loads_nothing_from_the_internet():
    assert not re.search(r'(?:src|href)="https?://|@import|url\(https?:', TPL)


def _data(name):
    html = (ROOT / "gui" / name).read_text(encoding="utf-8")
    return html, json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1).replace("<\\/", "</"))


def test_the_architecture_tab_shows_every_real_n8n_step():
    arch = _data("accounts.html")[1]["arch"]
    files = sorted((ROOT / "n8n" / "workflows").glob("*.json"))
    assert sorted(arch["workflows"]) == [f.name[:2] for f in files]
    for f in files:
        real, w = json.loads(f.read_text(encoding="utf-8")), arch["workflows"][f.name[:2]]
        assert [n["name"] for n in w["nodes"]] == [n["name"] for n in real["nodes"]]
        assert all(n["text"] and n["kind"] in arch["kinds"] for n in w["nodes"])
        for r in w["routes"]:
            names = [s[0] for s in r["steps"]]
            assert all([a, b] in w["edges"] for a, b in zip(names, names[1:])), r["name"]
    known = {p["id"] for lane in arch["lanes"] for p in lane["items"]}
    assert {p for w in arch["workflows"].values() for n in w["nodes"] for p in n["parts"]} <= known


def test_the_demo_file_stands_alone():
    html, data = _data("demo.html")
    assert "Lab copy of a ticket" in data["demo"] and "demo" not in _data("accounts.html")[1]
    assert not re.search(r'<(?:script|link|img)[^>]+(?:src|href)="', html.split('<script id="data"')[0])
    assert not re.search(r"https://[a-z0-9-]+\.(?:atlassian\.net|lightning\.force\.com|trycloudflare\.com)", html)


def test_no_name_is_declared_twice_in_the_page_script():
    """One repeated top-level const stops the whole script, and the page stays empty."""
    script = TPL.split("<script>")[-1]
    names = [n for line in script.splitlines() if re.match(r"(?:const|let) ", line)
             for n in re.findall(r"(?:^(?:const|let) |, )(\w+) = ", re.sub(r"\{[^{}]*\}|\([^()]*\)|\[[^\[\]]*\]", "", line.split("=>")[0]))]
    names += re.findall(r"^function (\w+)", script, re.M)
    assert "AR_STATE" in names and not {n for n in names if names.count(n) > 1}
