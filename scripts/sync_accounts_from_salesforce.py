"""Copy the account facts the triage service needs from Salesforce into a JSON file.

Read-only: one SOQL query, no writes. Accounts are included when Triage_Account_Id__c is set.

    sf org login web --alias triage-dev
    python scripts/sync_accounts_from_salesforce.py --org triage-dev --out data/accounts.live.json
    # then ACCOUNTS_FILE=/srv/live/accounts.live.json in .env and: docker compose up -d triage

Without the Salesforce CLI: --instance-url https://... and SF_ACCESS_TOKEN in the environment.
Field list: docs/specs/data-model.md and docs/setup/05-salesforce.md.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

API = "v62.0"
SOQL = (
    "SELECT Id, Name, Website, Tier__c, VIP__c, ICP__c, ARR__c, Support_Slack_Channel__c, Renewal_Date__c, "
    "Triage_Account_Id__c, CSM__c, CSM__r.Name, CSM__r.Slack_User_Id__c, "
    "Account_Supervisor__c, Account_Supervisor__r.Name, Account_Supervisor__r.Slack_User_Id__c, "
    "(SELECT CloseDate FROM Opportunities WHERE Type = 'Renewal' AND IsClosed = false ORDER BY CloseDate LIMIT 1), "
    "(SELECT Name, MobilePhone FROM Contacts WHERE MobilePhone != null) "
    "FROM Account WHERE Triage_Account_Id__c != null"
)


def domain_of(website: str | None) -> str | None:
    if not website:
        return None
    host = urlparse(website if "//" in website else "//" + website).hostname or ""
    host = host.lower()
    return host[4:] if host.startswith("www.") else host or None


def to_record(a: dict) -> dict:
    csm, sup = a.get("CSM__r") or {}, a.get("Account_Supervisor__r") or {}
    opps = ((a.get("Opportunities") or {}).get("records")) or []
    contacts = ((a.get("Contacts") or {}).get("records")) or []
    return {
        "id": a["Triage_Account_Id__c"],
        "sf_id": a["Id"],
        "name": a["Name"],
        "domain": domain_of(a.get("Website")),
        "slack_channel": a.get("Support_Slack_Channel__c"),
        "tier": (a.get("Tier__c") or "standard").lower(),
        "arr_usd": float(a.get("ARR__c") or 0),
        "vip": bool(a.get("VIP__c")),
        "icp": bool(a.get("ICP__c")),
        "csm": csm.get("Name"),
        "csm_slack": csm.get("Slack_User_Id__c"),
        "csm_sf_user_id": a.get("CSM__c"),
        "supervisor": sup.get("Name"),
        "supervisor_slack": sup.get("Slack_User_Id__c"),
        "supervisor_sf_user_id": a.get("Account_Supervisor__c"),
        "renewal_date": (opps[0]["CloseDate"] if opps else a.get("Renewal_Date__c")),
        "_mobiles": [{"phone": c["MobilePhone"], "name": c.get("Name")} for c in contacts],
    }


def credentials(org: str | None, instance_url: str | None) -> tuple[str, str]:
    if org:
        out = subprocess.run(["sf", "org", "display", "--target-org", org, "--json"],
                             check=True, capture_output=True, text=True).stdout
        r = json.loads(out)["result"]
        return r["instanceUrl"], r["accessToken"]
    token = os.environ.get("SF_ACCESS_TOKEN")
    if not (instance_url and token):
        sys.exit("Give --org, or --instance-url with SF_ACCESS_TOKEN set.")
    return instance_url, token


def fetch(instance_url: str, token: str) -> list[dict]:
    import httpx
    url, rows = f"{instance_url}/services/data/{API}/query", []
    params: dict | None = {"q": SOQL}
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=30) as c:
        while url:
            r = c.get(url, params=params)
            r.raise_for_status()
            body = r.json()
            rows += body["records"]
            url = f"{instance_url}{body['nextRecordsUrl']}" if body.get("nextRecordsUrl") else None
            params = None
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org")
    ap.add_argument("--instance-url")
    ap.add_argument("--out", default="data/accounts.live.json")
    a = ap.parse_args()
    records = [to_record(r) for r in fetch(*credentials(a.org, a.instance_url))]
    # The service reads WhatsApp numbers from one top-level list (pipeline.AccountDirectory).
    whatsapp = [{"phone": "+" + "".join(ch for ch in m["phone"] if ch.isdigit()), "name": m["name"], "account_id": r["id"]}
                for r in records for m in r.pop("_mobiles")]
    missing = [r["name"] for r in records if not r["domain"]]
    if missing:
        print("Warning: no Website (domain) on:", ", ".join(missing), file=sys.stderr)
    Path(a.out).write_text(json.dumps({"_note": "Synced from Salesforce; do not edit by hand.", "accounts": records,
                                         "whatsapp_contacts": whatsapp}, indent=1))
    print(f"Wrote {len(records)} accounts to {a.out}")


if __name__ == "__main__":
    main()
