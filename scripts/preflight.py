#!/usr/bin/env python3
"""Pre-flight check for the triage lab. Standard library only, so it runs before `pip install`.

    python scripts/preflight.py

Nothing is installed, changed or uploaded. The output contains no secrets, so students can
paste it to the instructor.

Optional account checks read these environment variables. They are used only to call the
service they belong to, and are never printed:
    JIRA_BASE_URL  JIRA_EMAIL  JIRA_API_TOKEN     e.g. https://yourname.atlassian.net
    SLACK_BOT_TOKEN                               the xoxb- token of YOUR OWN Slack app
Without them those checks are skipped.

Exit code: 0 when nothing failed (warnings are fine), 1 when at least one check failed.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import locale
import os
import platform
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"
results: list[tuple[str, str, str, str]] = []


def add(level: str, name: str, detail: str = "", fix: str = "") -> None:
    results.append((level, name, detail, fix))


def run(cmd: list[str], timeout: int = 25) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or p.stderr or "").strip()
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def http(url: str, method: str = "GET", headers: dict | None = None, data: bytes | None = None,
         timeout: int = 12) -> tuple[int | None, bytes]:
    """Returns (status, body). Any HTTP answer counts as 'reachable'; None means no connection."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(200_000)
    except urllib.error.HTTPError as e:
        try:
            body = e.read(200_000)
        except Exception:
            body = b""
        return e.code, body
    except Exception:
        return None, b""


# --------------------------------------------------------------------------- checks

def check_python() -> None:
    v = sys.version_info
    label = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 12):
        add(PASS, "Python", label)
    else:
        add(FAIL, "Python", f"{label} is too old", "Install Python 3.12 or newer from python.org")


def check_encoding() -> None:
    enc = (locale.getpreferredencoding(False) or "").lower().replace("-", "")
    if enc == "utf8" or os.environ.get("PYTHONUTF8") == "1" or sys.flags.utf8_mode:
        add(PASS, "Text encoding", "UTF-8")
    else:
        add(WARN, "Text encoding", f"default is {enc}, tests may fail reading files",
            "Windows PowerShell:  setx PYTHONUTF8 1   (then open a new window)")


def check_disk() -> None:
    free_gb = shutil.disk_usage(Path.cwd().anchor or "/").free / 1e9
    if free_gb >= 15:
        add(PASS, "Free disk", f"{free_gb:.0f} GB")
    elif free_gb >= 8:
        add(WARN, "Free disk", f"{free_gb:.0f} GB (15 GB is comfortable)", "Free some space before pulling images")
    else:
        add(FAIL, "Free disk", f"{free_gb:.0f} GB", "The Docker images need about 8 GB; free some space")


def check_docker() -> None:
    if not shutil.which("docker"):
        add(FAIL, "Docker installed", "docker command not found",
            "Install Docker Desktop (pre-work guide, step 1), then open a NEW terminal")
        return
    rc, out = run(["docker", "--version"])
    add(PASS if rc == 0 else FAIL, "Docker installed", out if rc == 0 else out)
    rc, out = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=40)
    if rc == 0:
        add(PASS, "Docker engine running", f"engine {out}")
    else:
        add(FAIL, "Docker engine running", "cannot reach the engine",
            "Open Docker Desktop and wait until it says the engine is running")
    rc, out = run(["docker", "compose", "version", "--short"])
    add(PASS if rc == 0 else FAIL, "Docker Compose", out,
        "" if rc == 0 else "Update Docker Desktop; Compose v2 is included")


def check_ports() -> None:
    for port, what in ((5678, "n8n"), (8080, "triage service")):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            busy = s.connect_ex(("127.0.0.1", port)) == 0
        if busy:
            add(WARN, f"Port {port} ({what})", "already in use",
                "Fine if this is the lab stack already running; otherwise stop the other program")
        else:
            add(PASS, f"Port {port} ({what})", "free")


def check_lab_stack(root: Path = Path(__file__).resolve().parents[1], url: str = "http://127.0.0.1:8080/healthz") -> None:
    """Started once is not the same as working: a service that stops at start-up leaves n8n looking fine."""
    if not (root / ".env").exists():
        add(WARN, "Lab settings (.env)", "not created yet", "Run: python scripts/make_env.py  (pre-work guide, step 8)")
        return
    add(PASS, "Lab settings (.env)", "found (contents not read)")
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            ok = b'"ok":true' in r.read().replace(b" ", b"")
    except urllib.error.HTTPError:
        ok = False
    except OSError:
        add(SKIP, "Lab service", "not running (start it with: docker compose up -d)")
        return
    add(PASS if ok else FAIL, "Lab service", "answers" if ok else "port 8080 answers, but not as the lab service",
        "" if ok else "Send your instructor the output of: docker compose logs --tail 20 triage")


def check_internet() -> None:
    hosts = [
        ("Docker Hub", "https://registry-1.docker.io/v2/"),
        ("n8n image registry", "https://docker.n8n.io/"),
        ("GitHub registry (ghcr.io)", "https://ghcr.io/v2/"),
        ("PyPI (pip)", "https://pypi.org/simple/"),
        ("Slack", "https://slack.com/api/api.test"),
        ("Atlassian login", "https://id.atlassian.com/"),
    ]
    for name, url in hosts:
        status, _ = http(url, method="GET", timeout=12)
        if status is None:
            add(FAIL, f"Reach {name}", "no connection",
                "Check your network, VPN, proxy or firewall; school networks often block registries")
        else:
            add(PASS, f"Reach {name}", f"answered (HTTP {status})")


def check_packages() -> None:
    """The student lab folder has a top-level requirements.txt; the full build pack keeps its own under services/triage."""
    full = Path("services/triage/requirements.txt").exists()
    wanted = {"mcp": "mcp", "langchain_core": "langchain-core"}
    if full:
        wanted.update({"langsmith": "langsmith", "langchain_openai": "langchain-openai", "fastapi": "fastapi", "pytest": "pytest"})
    else:
        wanted["langchain_anthropic"] = "langchain-anthropic"
    missing = [pip for mod, pip in wanted.items() if importlib.util.find_spec(mod) is None]
    if not missing:
        add(PASS, "Python packages", ", ".join(wanted.values()) + " found")
    else:
        add(WARN, "Python packages", "missing: " + ", ".join(missing),
            "In your virtual environment:  pip install -r " + ("services/triage/requirements.txt" if full else "requirements.txt"))


def check_venv() -> None:
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        add(PASS, "Virtual environment", "active")
    else:
        add(WARN, "Virtual environment", "not active (using the system Python)",
            "python -m venv .venv  then activate it (see pre-work part 2)")


def check_jira() -> None:
    base = os.environ.get("JIRA_BASE_URL", "").strip().rstrip("/")
    email = os.environ.get("JIRA_EMAIL", "").strip()
    token = os.environ.get("JIRA_API_TOKEN", "").strip()
    if not (base and email and token):
        add(SKIP, "Jira account", "JIRA_BASE_URL / JIRA_EMAIL / JIRA_API_TOKEN not set (optional)")
        return
    if not (base.startswith("https://") and base.split("/")[2].endswith(".atlassian.net")):
        add(FAIL, "Jira account", "JIRA_BASE_URL must look like https://yourname.atlassian.net",
            "No path, no trailing slash. Credentials are only sent to *.atlassian.net")
        return
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    hdr = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
    status, body = http(f"{base}/rest/api/3/myself", headers=hdr)
    if status == 200:
        who = json.loads(body or b"{}").get("displayName", "?")
        add(PASS, "Jira account", f"signed in as {who}")
    elif status in (401, 403):
        add(FAIL, "Jira account", f"HTTP {status}: email or API token not accepted",
            "Use the email of the Atlassian account that created the token; create a fresh token if unsure")
        return
    else:
        add(FAIL, "Jira account", f"unexpected answer (HTTP {status})", "Check JIRA_BASE_URL")
        return
    status, _ = http(f"{base}/rest/api/3/project/SUP", headers=hdr)
    if status == 200:
        add(PASS, "Jira project SUP", "exists")
    else:
        add(WARN, "Jira project SUP", "not found yet", "Fine before class; we create it together")


def check_slack() -> None:
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    if not token:
        add(SKIP, "Slack app", "SLACK_BOT_TOKEN not set (optional)")
        return
    if not token.startswith("xoxb-"):
        add(FAIL, "Slack app", "SLACK_BOT_TOKEN should start with xoxb- (the Bot User OAuth Token)",
            "Slack app settings > OAuth & Permissions > Bot User OAuth Token")
        return
    status, body = http("https://slack.com/api/auth.test", method="POST",
                        headers={"Authorization": f"Bearer {token}"}, data=b"")
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        data = {}
    if data.get("ok"):
        add(PASS, "Slack app", f"bot '{data.get('user', '?')}' in workspace '{data.get('team', '?')}'")
    else:
        add(FAIL, "Slack app", f"Slack said: {data.get('error', f'HTTP {status}')}",
            "Reinstall the app to the workspace and copy the token again")


def check_model_key() -> None:
    names = [n for n in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY") if os.environ.get(n)]
    if names:
        add(PASS, "Model API key", "set: " + ", ".join(names) + " (value not shown)")
    else:
        add(SKIP, "Model API key", "none set (only needed if the class uses a hosted model)")


# --------------------------------------------------------------------------- main

def main() -> int:
    print(f"Triage lab pre-flight   {platform.system()} {platform.release()}   Python {platform.python_version()}")
    print("-" * 78)
    for fn in (check_python, check_encoding, check_venv, check_packages, check_disk, check_docker,
               check_ports, check_lab_stack, check_internet, check_jira, check_slack, check_model_key):
        try:
            fn()
        except Exception as e:  # a broken check must never hide the others
            add(WARN, fn.__name__, f"check crashed: {type(e).__name__}: {e}")
    width = max(len(r[1]) for r in results)
    for level, name, detail, fix in results:
        print(f"[{level}] {name.ljust(width)}  {detail}")
        if fix and level in (WARN, FAIL):
            print(f"       -> {fix}")
    print("-" * 78)
    counts = {k: sum(1 for r in results if r[0] == k) for k in (PASS, WARN, FAIL, SKIP)}
    print(f"{counts[PASS]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed, {counts[SKIP]} skipped")
    if counts[FAIL]:
        print("NOT READY: fix the FAIL lines above, then run this again.")
        return 1
    print("READY." + (" (Warnings are fine, but read them.)" if counts[WARN] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
