"""Create your local .env from .env.example, with fresh random secrets (nothing is printed).

    python scripts/make_env.py                              # then edit APPROVER_SLACK_IDS and INTERNAL_DOMAINS
    python scripts/make_env.py --approver U0123ABCD --domain mycompany.example

Refuses to overwrite an existing .env. Model keys (ANTHROPIC_API_KEY ...) and LANGSMITH_API_KEY stay empty:
type those into the file yourself, never into a chat.
"""
from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERATE = ("POSTGRES_PASSWORD", "TRIAGE_OWNER_PASSWORD", "TRIAGE_APP_PASSWORD", "N8N_DB_PASSWORD", "LITELLM_DB_PASSWORD",
            "REDIS_PASSWORD", "TRIAGE_SERVICE_TOKEN", "TRIAGE_ADMIN_TOKEN", "PII_HMAC_KEY", "N8N_ENCRYPTION_KEY",
            "N8N_WEBHOOK_TOKEN", "LITELLM_MASTER_KEY")


def build(template: str, approver: str | None = None, domain: str | None = None) -> tuple[str, list[str]]:
    made, out = [], []
    for line in template.splitlines():
        m = re.match(r"^([A-Z0-9_]+)=([^#\n]*?)(\s*#.*)?$", line)
        if m:
            key, val, comment = m.group(1), m.group(2).strip(), m.group(3) or ""
            if key in GENERATE and not val:
                line = f"{key}={secrets.token_hex(32)}{comment}"
                made.append(key)
            elif key == "APPROVER_SLACK_IDS" and approver:
                line = f"{key}={approver}{comment}"
            elif key == "INTERNAL_DOMAINS" and domain:
                line = f"{key}={domain}{comment}"
        out.append(line)
    return "\n".join(out) + "\n", made


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--approver", help="your Slack member id (starts with U)")
    ap.add_argument("--domain", help="your email domain, for example mycompany.example")
    a = ap.parse_args()
    dest = ROOT / ".env"
    if dest.exists():
        print(".env already exists: leaving it alone. Delete it first if you really want a new one.")
        return 1
    text, made = build((ROOT / ".env.example").read_text(encoding="utf-8"), a.approver, a.domain)
    dest.write_text(text, encoding="utf-8", newline="\n")
    print(f"Created .env with {len(made)} generated secrets (values not shown).")
    print("Still yours to set: APPROVER_SLACK_IDS, INTERNAL_DOMAINS, and optionally LANGSMITH_API_KEY and model keys.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
