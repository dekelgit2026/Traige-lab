import os
import shutil
import subprocess
import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import break_it  # noqa: E402


@pytest.mark.parametrize("name", sorted(break_it.BREAKS))
def test_every_break_applies_once_and_restores_exactly(tmp_path, name):
    rel = break_it.BREAKS[name][0]
    (tmp_path / rel).parent.mkdir(parents=True)
    shutil.copy(ROOT / rel, tmp_path / rel)
    before = (tmp_path / rel).read_bytes()
    break_it.apply(name, tmp_path)
    assert (tmp_path / rel).read_bytes() != before
    with pytest.raises(SystemExit):                 # a second apply must refuse, not stack changes
        break_it.apply(name, tmp_path)
    assert break_it.restore(tmp_path) == [rel]
    assert (tmp_path / rel).read_bytes() == before


@pytest.mark.parametrize("name", [None, *sorted(break_it.BREAKS)])
def test_every_break_shows_in_the_test_set(tmp_path, name):
    """The homework asks "which cases changed?": a break that changes no case leaves nothing to find."""
    for d in ("services", "config", "tests", "eval", "scripts", "data"):
        shutil.copytree(ROOT / d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__", "results", "live"))

    def failing():
        p = subprocess.run([sys.executable, str(tmp_path / "scripts" / "langsmith_eval.py"), "--local"], capture_output=True, text=True,
                           encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=60)
        assert "46 cases" in p.stdout, p.stderr[-500:]
        return {line.split()[1] for line in p.stdout.splitlines() if line.startswith("FAIL")}
    before = failing()
    assert before == {"I01", "A03", "A06"}     # the three the class discusses
    if name:
        break_it.apply(name, tmp_path)
        assert failing() > before


def test_make_env_generates_secrets_and_keeps_keys_empty():
    import make_env
    text, made = make_env.build((ROOT / ".env.example").read_text(encoding="utf-8"), "U0TEST123", "acme.example")
    kv = dict(l.split("=", 1) for l in text.splitlines() if "=" in l and not l.startswith("#"))
    val = lambda k: kv[k].split("#")[0].strip()
    assert set(made) == set(make_env.GENERATE)
    assert all(len(val(k)) == 64 for k in make_env.GENERATE) and len({val(k) for k in make_env.GENERATE}) == len(make_env.GENERATE)
    assert val("APPROVER_SLACK_IDS") == "U0TEST123" and val("INTERNAL_DOMAINS") == "acme.example"
    assert val("ANTHROPIC_API_KEY") == "" and val("LANGSMITH_API_KEY") == ""
