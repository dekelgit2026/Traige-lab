import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "sync", Path(__file__).resolve().parents[1] / "scripts" / "sync_accounts_from_salesforce.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def test_domain_of():
    assert sync.domain_of("https://www.northwind.example/about") == "northwind.example"
    assert sync.domain_of("helioshealth.example") == "helioshealth.example"
    assert sync.domain_of(None) is None


def test_to_record_prefers_open_renewal_opportunity():
    row = {"Id": "001A", "Name": "Northwind", "Website": "https://northwind.example", "Tier__c": "Strategic",
           "VIP__c": True, "ICP__c": False, "ARR__c": 820000, "Triage_Account_Id__c": "ACC-001",
           "Renewal_Date__c": "2027-03-01", "CSM__c": "005M", "CSM__r": {"Name": "Maya", "Slack_User_Id__c": "U1"},
           "Account_Supervisor__c": None, "Account_Supervisor__r": None,
           "Opportunities": {"records": [{"CloseDate": "2027-02-28"}]},
           "Contacts": {"records": [{"Name": "Ellis", "MobilePhone": "+15550100"}]}}
    r = sync.to_record(row)
    assert r["id"] == "ACC-001" and r["sf_id"] == "001A" and r["tier"] == "strategic"
    assert r["renewal_date"] == "2027-02-28" and r["csm_slack"] == "U1" and r["supervisor"] is None
    assert r["_mobiles"] == [{"phone": "+15550100", "name": "Ellis"}] and r["arr_usd"] == 820000.0


def test_to_record_falls_back_to_account_renewal_date():
    row = {"Id": "001B", "Name": "X", "Website": None, "Triage_Account_Id__c": "ACC-9", "Renewal_Date__c": "2027-01-01"}
    r = sync.to_record(row)
    assert r["renewal_date"] == "2027-01-01" and r["domain"] is None and r["vip"] is False
