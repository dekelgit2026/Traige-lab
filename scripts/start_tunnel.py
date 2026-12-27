"""Opens a public address for Slack and points the local n8n at it. Leave it running; Ctrl+C closes the address.

    python scripts/start_tunnel.py

Slack can only send questions to a public address. Free Cloudflare addresses are temporary and change every time, so after
each start paste the printed address into the Slack app once: api.slack.com/apps > your ask bot > Event Subscriptions.
Needs cloudflared, on the PATH or in ../tools (set CLOUDFLARED to use another copy). n8n is reachable from the internet
while this runs: it keeps its own login, and the Slack address accepts only requests signed by Slack.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
ADDRESS = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com")


def with_address(env: str, url: str) -> str:
    """The .env text with PUBLIC_WEBHOOK_URL set to this address, and every other line untouched."""
    line = f"PUBLIC_WEBHOOK_URL={url}/"
    new, n = re.subn(r"(?m)^PUBLIC_WEBHOOK_URL=[^\r\n]*", lambda _: line, env, count=1)
    return new if n else env.rstrip("\n") + f"\n{line}\n"


def slack_path() -> str:
    import json
    wf = json.loads((ROOT / "n8n" / "workflows" / "06-ask-the-data.json").read_text(encoding="utf-8"))
    return next(n["webhookId"] for n in wf["nodes"] if n["type"].endswith("slackTrigger"))


def main() -> int:
    exe = os.getenv("CLOUDFLARED") or shutil.which("cloudflared") or next((str(p) for p in (ROOT.parent / "tools", ROOT.parent.parent / "tools")
                                                                         for p in [p / "cloudflared.exe"] if p.exists()), None)
    if not exe:
        sys.exit("cloudflared was not found. Put it on the PATH or in a 'tools' folder next to the project.")
    p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", "http://localhost:5678"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    ready = lost = False
    log = (Path(exe).parent if (ROOT.parent in Path(exe).parents or ROOT.parent.parent in Path(exe).parents) else ROOT / "data") / "tunnel.log"
    print("Asking Cloudflare for an address...", flush=True)
    try:
        for line in p.stdout:
            with log.open("a", encoding="utf-8") as f:
                f.write(line)
            if " ERR " in line and not ready:
                print(line.strip()[:200], flush=True)
            m = ADDRESS.search(line)
            if m and not ready:
                ready = True
                ENV.write_bytes(with_address(ENV.read_bytes().decode("utf-8"), m.group(0)).encode("utf-8"))      # bytes: keeps Windows line endings
                subprocess.run(["docker", "compose", "up", "-d", "n8n", "n8n-worker", "triage"], cwd=ROOT, check=True, capture_output=True)
                print(f"\nTunnel is open. Paste this into Slack > Event Subscriptions > Request URL:\n\n  {m.group(0)}/webhook/{slack_path()}/webhook\n", flush=True)
            if "Tunnel not found" in line and not lost:
                lost = True
                print("Cloudflare removed this address. Press Ctrl+C and run the script again for a new one.", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        p.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
