"""Connect the dashboard's ticket ids to real records in Jira or Salesforce.

    python scripts/set_links.py links.json          # merge the output of workflow 09, or a file you wrote
    python scripts/set_links.py --show

The result is gui/links.local.json. It names your own Jira site or Salesforce org, so git ignores it and the student
pack never contains it. Without it, every ticket id still opens the lab's own record page.

    {"jira": {"base": "https://YOUR-SITE.atlassian.net/browse/{id}", "ids": {"SUP-105": "SUP-5"}}}
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "gui" / "links.local.json"
HOSTS = {"jira": r"https://[a-z0-9-]+\.atlassian\.net/", "salesforce": r"https://[a-z0-9.-]+\.(?:lightning\.force|my\.salesforce)\.com/"}


def check(new: dict) -> dict:
    """Only a known system, on that system's own domain, with plain ids: a link is something people click."""
    for system, v in new.items():
        if system not in HOSTS:
            raise ValueError(f"unknown system {system!r}; use {' or '.join(HOSTS)}")
        if not re.match(HOSTS[system], v["base"]) or "{id}" not in v["base"]:
            raise ValueError(f"{system}: base must be an address on that system and contain {{id}}")
        for k, i in v["ids"].items():
            if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", k) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", i):
                raise ValueError(f"{system}: {k!r} -> {i!r} is not a plain id")
    return new


def main(argv: list[str]) -> int:
    now = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    if argv and argv[0] != "--show":
        new = json.loads(Path(argv[0]).read_text(encoding="utf-8-sig"))
        new = new[0] if isinstance(new, list) else new                     # n8n shows its output as a list
        now.update(check(new.get("json", new)))
        OUT.write_text(json.dumps(now, indent=1), encoding="utf-8")
    print("\n".join(f"{s}: {len(v['ids'])} linked records" for s, v in now.items()) or "No links yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
