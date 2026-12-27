"""Builds mock Salesforce data for a Developer Edition org, in data/salesforce/.

Everything is invented: .example domains, 555 phone numbers, made-up people.
Contacts reuse the sender addresses and WhatsApp numbers of tests/testset.jsonl,
so a message from the test set matches a real Contact once imported.

    python scripts/build_salesforce_seed.py

Outputs
  01_accounts.csv          Data Import Wizard > Accounts and Contacts (12 customers)
  02_contacts.csv          Data Import Wizard > Accounts and Contacts, match Account by Name
  03_leads.csv             Data Import Wizard > Leads (30 prospects)
  tree/plan.json + *.json  sf data import tree --plan data/salesforce/tree/plan.json
                           (accounts, contacts, renewal opportunities, open cases in one go;
                           needs the Salesforce CLI)
"""
from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "salesforce"
TODAY = date(2026, 12, 23)

INDUSTRY = {"ACC-001": "Transportation", "ACC-002": "Healthcare", "ACC-003": "Education", "ACC-004": "Retail",
            "ACC-005": "Finance", "ACC-006": "Media", "ACC-007": "Legal", "ACC-008": "Transportation",
            "ACC-009": "Technology", "ACC-010": "Manufacturing", "ACC-011": "Food & Beverage", "ACC-012": "Telecommunications"}
COUNTRY = {"EMEA": "Germany", "NA": "United States", "APAC": "Singapore"}

# (account id, first, last, title, email local part or None, mobile or None)
CONTACTS = [
    ("ACC-001", "Ellis", "Grant", "VP Operations", "dispatch", "+15550100101"),
    ("ACC-001", "Dana", "Okafor", "CFO", "cfo", None),
    ("ACC-001", "Dan", "Morrow", "IT Manager", "dan", None),
    ("ACC-002", "Rafael", "Ito", "Head of IT", "it", None),
    ("ACC-002", "Mira", "Holt", "Security Lead", "security", None),
    ("ACC-003", "Priya", "Raman", "Operations Director", "ops", "+15550100202"),
    ("ACC-003", "Tom", "Becker", "IT Admin", "it", None),
    ("ACC-004", "Grace", "Lindqvist", "Finance Manager", "finance", None),
    ("ACC-005", "Sami", "Haddad", "COO", "ops", None),
    ("ACC-006", "Lea", "Fontaine", "Founder", "hello", None),
    ("ACC-007", "Aaron", "Feld", "General Counsel", "counsel", None),
    ("ACC-007", "Nina", "Park", "Paralegal", "paralegal", None),
    ("ACC-008", "Oskar", "Lund", "Product Manager", "pm", None),
    ("ACC-008", "Ruth", "Adler", "Security Officer", "security", None),
    ("ACC-008", "Ben", "Carter", "HR Director", "hr", None),
    ("ACC-009", "Yara", "Nassar", "Data Lead", "data", None),
    ("ACC-010", "Jonas", "Weber", "Plant Operations Lead", "plant-ops", "+15550100303"),
    ("ACC-010", "Helen", "Brooks", "CFO", "cfo", None),
    ("ACC-010", "Victor", "Sato", "IT Director", "it", None),
    ("ACC-011", "Marco", "Rossi", "Owner", "owner", None),
    ("ACC-012", "Anya", "Petrova", "Procurement Lead", "procurement", None),
    ("ACC-012", "Kenji", "Mori", "API Team Lead", "api-team", None),
]

LEAD_COMPANIES = [
    ("Bluefin Shipping", "Transportation"), ("Crescent Clinics", "Healthcare"), ("Northstar Academy", "Education"),
    ("Harbor Goods", "Retail"), ("Ledgerly", "Finance"), ("Paper Moon Media", "Media"), ("Stone & Vale LLP", "Legal"),
    ("Tandem Bikes", "Transportation"), ("Signal Labs", "Technology"), ("Forge Works", "Manufacturing"),
    ("Greenleaf Grocers", "Food & Beverage"), ("Skyline Networks", "Telecommunications"), ("Riverbend Hotels", "Hospitality"),
    ("Polar Data", "Technology"), ("Summit Insurance", "Insurance"),
]
FIRST = ["Ava", "Liam", "Noa", "Ethan", "Maya", "Omar", "Zoe", "Ilan", "Sara", "Leo", "Tamar", "Ravi", "Chloe", "Yosef", "Ines"]
LAST = ["Levin", "Diaz", "Kaplan", "Nguyen", "Moreau", "Singh", "Cohen", "Okoye", "Berg", "Rahman", "Silva", "Tan", "Weiss", "Novak", "Avraham"]
TITLES = ["Head of Support", "VP Customer Success", "Operations Manager", "CTO", "IT Director", "COO", "Procurement Manager"]
STATUSES = ["Open - Not Contacted", "Working - Contacted", "Working - Contacted", "Closed - Not Converted"]
SOURCES = ["Web", "Phone Inquiry", "Partner Referral", "Purchased List", "Other"]
RATINGS = ["Hot", "Warm", "Warm", "Cold"]


def load_accounts() -> list[dict]:
    return json.loads((ROOT / "data" / "accounts.json").read_text(encoding="utf-8"))["accounts"]


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def accounts_rows(accs: list[dict]) -> list[dict]:
    return [{"Account Name": a["name"], "Website": f"https://{a['domain']}", "Type": "Customer",
             "Industry": INDUSTRY[a["id"]], "Billing Country": COUNTRY[a["region"]],
             "Phone": f"+1 555 01{i:02d} 1000", "Tier__c": a["tier"].title(), "VIP__c": str(a["vip"]).upper(),
             "ICP__c": str(a["icp"]).upper(), "ARR__c": a["arr_usd"], "Support_Slack_Channel__c": a["slack_channel"],
             "Renewal_Date__c": a["renewal_date"], "Triage_Account_Id__c": a["id"]}
            for i, a in enumerate(accs, 1)]


def contacts_rows(accs: dict) -> list[dict]:
    return [{"Account Name": accs[aid]["name"], "First Name": fn, "Last Name": ln, "Title": title,
             "Email": f"{local}@{accs[aid]['domain']}" if local else "", "Mobile": mobile or ""}
            for aid, fn, ln, title, local, mobile in CONTACTS]


def leads_rows(rng: random.Random) -> list[dict]:
    rows = []
    for i in range(30):
        company, industry = LEAD_COMPANIES[i % len(LEAD_COMPANIES)]
        r = i // len(LAST)                      # second round: different people at the same companies
        fn, ln = FIRST[(i + 4 * r) % len(FIRST)], LAST[(i * 7 + 3 * r) % len(LAST)]
        domain = company.lower().replace("&", "and").replace(" ", "") + ".example"
        rows.append({"First Name": fn, "Last Name": ln, "Company": company, "Title": rng.choice(TITLES),
                     "Email": f"{fn.lower()}.{ln.lower()}@{domain}", "Phone": f"+1 555 02{i:02d} {rng.randint(1000, 9999)}",
                     "Industry": industry, "Lead Source": rng.choice(SOURCES), "Lead Status": rng.choice(STATUSES),
                     "Rating": rng.choice(RATINGS), "No. of Employees": rng.choice([25, 60, 120, 300, 800, 2500]),
                     "Annual Revenue": rng.choice([2, 5, 12, 40, 150]) * 1_000_000,
                     "Description": "Mock lead for testing. Invented company and person."})
    return rows


def tree(accs: list[dict]) -> dict[str, dict]:
    by_id = {a["id"]: a for a in accs}
    account_records, contact_records, opp_records, case_records = [], [], [], []
    for a in accs:
        ref = a["id"].replace("-", "")
        account_records.append({"attributes": {"type": "Account", "referenceId": ref}, "Name": a["name"],
                                "Website": f"https://{a['domain']}", "Type": "Customer", "Industry": INDUSTRY[a["id"]],
                                "BillingCountry": COUNTRY[a["region"]], "Tier__c": a["tier"].title(),
                                "VIP__c": a["vip"], "ICP__c": a["icp"], "ARR__c": a["arr_usd"],
                                "Support_Slack_Channel__c": a["slack_channel"], "Renewal_Date__c": a["renewal_date"],
                                "Triage_Account_Id__c": a["id"]})
        opp_records.append({"attributes": {"type": "Opportunity", "referenceId": f"{ref}REN"},
                            "Name": f"{a['name']} renewal {a['renewal_date'][:4]}", "AccountId": f"@{ref}",
                            "Type": "Renewal", "StageName": "Prospecting", "CloseDate": a["renewal_date"],
                            "Amount": a["arr_usd"]})
    for n, (aid, fn, ln, title, local, mobile) in enumerate(CONTACTS):
        rec = {"attributes": {"type": "Contact", "referenceId": f"C{n:02d}"}, "FirstName": fn, "LastName": ln,
               "Title": title, "AccountId": f"@{aid.replace('-', '')}"}
        if local:
            rec["Email"] = f"{local}@{by_id[aid]['domain']}"
        if mobile:
            rec["MobilePhone"] = mobile
        contact_records.append(rec)
    for n, (aid, subject, status, prio) in enumerate([
            ("ACC-002", "SSO login loop after password reset", "New", "High"),
            ("ACC-004", "Invoice shows wrong VAT rate", "Working", "Medium"),
            ("ACC-009", "How to export dashboard to PDF", "New", "Low"),
            ("ACC-012", "API rate limit questions", "Working", "Medium")]):
        case_records.append({"attributes": {"type": "Case", "referenceId": f"K{n:02d}"}, "Subject": subject,
                             "Status": status, "Priority": prio, "Origin": "Email",
                             "AccountId": f"@{aid.replace('-', '')}"})
    return {"Account.json": {"records": account_records}, "Contact.json": {"records": contact_records},
            "Opportunity.json": {"records": opp_records}, "Case.json": {"records": case_records}}


def main() -> None:
    rng = random.Random(7)          # fixed seed: the same mock data on every run
    accs = load_accounts()
    OUT.mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "01_accounts.csv", accounts_rows(accs))
    write_csv(OUT / "02_contacts.csv", contacts_rows({a["id"]: a for a in accs}))
    write_csv(OUT / "03_leads.csv", leads_rows(rng))
    t = OUT / "tree"
    t.mkdir(exist_ok=True)
    files = tree(accs)
    for name, body in files.items():
        (t / name).write_text(json.dumps(body, indent=1))
    plan = [{"sobject": n[:-5], "saveRefs": True, "resolveRefs": True, "files": [n]} for n in files]
    (t / "plan.json").write_text(json.dumps(plan, indent=1))
    print(f"Wrote {OUT}: 12 accounts, {len(CONTACTS)} contacts, 30 leads, tree with opportunities and cases")


if __name__ == "__main__":
    main()
