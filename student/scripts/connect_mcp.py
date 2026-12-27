"""Step 1 of the lab: connect Claude to the three ticket systems, and check that each one answers.

    python scripts/connect_mcp.py

Run it with your virtual environment switched on. It writes .mcp.json, the file Claude Code reads, with the full path
of THIS Python, because the packages the servers need are installed only there. Safe to run again.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("salesforce", "jira", "helpdesk")


def config() -> dict:
    env = {"PYTHONPATH": str(ROOT / "services" / "sources"), "PYTHONUTF8": "1"}
    return {"mcpServers": {f"tickets-{s}": {"command": sys.executable, "args": ["-m", "ticketsrc.mcp_server", "--source", s],
                                            "env": env} for s in SOURCES}}


async def check(spec: dict) -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=spec["command"], args=spec["args"], env={**os.environ, **spec["env"]}, cwd=str(ROOT))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        res = await session.call_tool("ticket_stats", {})
        return sum(json.loads(res.content[0].text)["status"].values())


def main() -> int:
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("The lab packages are missing here. Switch on your virtual environment, then run:\n"
              "    pip install -r services/triage/requirements.txt")
        return 1
    cfg = config()
    (ROOT / ".mcp.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    failed = 0
    for name, spec in cfg["mcpServers"].items():
        try:
            print(f"[OK]   {name}: {asyncio.run(check(spec))} tickets")
        except Exception as e:
            failed += 1
            print(f"[FAIL] {name}: {type(e).__name__}: {e}")
    print("Now open this folder in Claude Code, approve the three servers, and type /mcp." if not failed
          else "Send the FAIL lines to your instructor.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
