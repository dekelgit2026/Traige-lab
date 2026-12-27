# 5. Salesforce (Developer Edition)

## Quick route for the lab: browser only, about 10 minutes
Nothing to install and no custom fields. It loads 12 invented customers and 9 cases, so the dashboard's Salesforce ids open real cases.
Use a Developer Edition org that holds nothing else. The full setup below is only needed when n8n should write triage results to Salesforce.

1. In Salesforce: Setup (gear icon) > search **External Client App Manager** > **New External Client App**. Name it `n8n lab` and add your email.
2. Open **API (Enable OAuth Settings)**, tick **Enable OAuth**, and paste this callback URL exactly: `http://localhost:5678/rest/oauth2-credential/callback`. Salesforce accepts this `http` address because it is `localhost`.
3. Scopes: **Manage user data via APIs (api)** and **Perform requests at any time (refresh_token, offline_access)**. Do not add *Full access*: the lab does not need it. Keep *Require secret for Web Server Flow* on. Create.
4. On the app's page: Settings > OAuth Settings > **Consumer Key and Secret**. Keep the page open. A new app can take up to 10 minutes to start working.
5. In n8n (`http://localhost:5678`): Credentials > Create > **Salesforce OAuth2 API**. Name it exactly `Salesforce triage integration`, environment **Production**. Developer Edition counts as production, not sandbox. Paste the key and the secret, press **Connect**, sign in and allow. Use a normal browser that allows pop-ups for `localhost`. Saving is not connecting: the form must say **Account connected**. (If you see `OAUTH_DISALLOWED_SCOPES`, n8n is asking for full access: check that `CREDENTIALS_OVERWRITE_DATA` in `docker-compose.yml` is in place and restart n8n.)
6. Open workflow **09 Load lab data into Salesforce**. In the *Config* node check `salesforce_instance_url` (your address ending in `.my.salesforce.com`). Pick the credential in the six nodes that start with `SF:`. Press **Execute workflow**.
7. Open the last node, **Links for the dashboard**, and copy its JSON output to a file called `links.json` in the project folder. Then run `python scripts/set_links.py links.json` and `docker compose up -d --build triage`.

Running workflow 09 again is safe: it looks for its own records first and adds only what is missing.

**What Developer Edition changes:** 15,000 API calls per 24 hours with no grace
allowance, small data storage, and two Salesforce licenses. Enough for building and
testing (the workflows use about 3 to 4 calls per routed request), not for production;
production needs your company's real org or a full sandbox.

## 1. Custom fields
Setup > Object Manager:

**Account**
| Label | API name | Type |
|---|---|---|
| Tier | `Tier__c` | Picklist: Strategic, Enterprise, Growth, Standard |
| VIP | `VIP__c` | Checkbox |
| ICP | `ICP__c` | Checkbox |
| ARR | `ARR__c` | Currency |
| CSM | `CSM__c` | Lookup(User) |
| Account supervisor | `Account_Supervisor__c` | Lookup(User) |
| Support Slack channel | `Support_Slack_Channel__c` | Text(20) |
| Renewal date | `Renewal_Date__c` | Date (fallback when no open renewal Opportunity) |
| Triage account id | `Triage_Account_Id__c` | Text(20), External ID, Unique |

**Activity** (covers Task)
| Triage key | `Triage_Key__c` | Text(40), External ID, Unique |

**Case**
| Triage key | `Triage_Key__c` | Text(40), External ID, Unique |

**User**
| Slack user id | `Slack_User_Id__c` | Text(20) |

**Case > Type** picklist: add values **Billing** and **Support** (the routing queues).
**Opportunity > Type**: make sure **Renewal** exists (it does by default on most orgs).

## 2. Integration user
1. Setup > Users > New: license **Salesforce Integration** (Developer Edition includes a few; otherwise use Salesforce), profile **Minimum Access - API Only Integrations**.
2. Permission set **Triage integration**:
   - Object permissions: Account, Contact, Opportunity, User: Read. Task: Read, Create. Case: Read, Create, Edit.
   - Field permissions: read on every Account field above; edit on `Triage_Key__c` for Task and Case.
   - System: API Enabled. Not "View All Data", not "Modify All Data".
3. Assign the permission set to the integration user.

## 3. OAuth app for n8n
1. Setup > **External Client App Manager** > New (orgs that still allow it can use App Manager > New Connected App instead).
2. Enable OAuth. Callback URL: `https://YOUR-N8N-HOST/rest/oauth2-credential/callback`. Scopes: `api`, `refresh_token, offline_access`.
3. Require secret for the web server flow; permitted users: admin-approved; add the Triage integration permission set.
4. Copy the consumer key and secret into your secrets store.
5. n8n credential **Salesforce triage integration** (Salesforce OAuth2): environment Production (Developer Edition counts as production), key and secret, then **Connect** and sign in **as the integration user**.
6. Set `salesforce_instance_url` (e.g. `https://yourname-dev-ed.develop.my.salesforce.com`) in the Config node.

## 4. Mock customers, contacts, leads, renewals and cases
All invented (`.example` domains, 555 numbers), built by `scripts/build_salesforce_seed.py` into `data/salesforce/`.
Contacts use the same email addresses and WhatsApp numbers as the test set, so test messages match real Contacts.
Create the custom fields in part 1 first, or their columns won't import.

| File | What | Import with |
|---|---|---|
| `01_accounts.csv` | 12 customer accounts with tier, VIP, ICP, ARR, renewal date | Data Import Wizard > Accounts and Contacts > Add new records |
| `02_contacts.csv` | 22 contacts linked by Account Name | Data Import Wizard > Accounts and Contacts > Add new records, match Account by Name |
| `03_leads.csv` | 30 prospects at 15 companies, mixed status, source and rating | Data Import Wizard > Leads > Add new records |
| `tree/` | Accounts, contacts, 12 renewal opportunities and 4 open cases in one go | `sf data import tree --plan data/salesforce/tree/plan.json --target-org triage-dev` (Salesforce CLI) |

Use either the three CSV files or the `tree/` import, not both, or you get duplicate accounts.
The Data Import Wizard can't load opportunities; without the CLI, add a Renewal opportunity by hand on one or two accounts.

**Wizard steps:** Setup > Quick Find **Data Import Wizard** > **Launch Wizard** > pick the object > **Add new records** > upload the file (CSV, UTF-8) > check the field mapping (map any unmapped column to the field of the same name) > **Start Import**. Results arrive by email and under Bulk Data Load Jobs.

**Afterwards:**
1. Set CSM and supervisor on a few accounts to users in your org (yourself is fine) and fill their `Slack_User_Id__c`.
2. Copy the real Salesforce ids, owners and renewal dates into a file the service reads:
```bash
sf org login web --alias triage-dev
python scripts/sync_accounts_from_salesforce.py --org triage-dev --out data/accounts.live.json
```
Then set `ACCOUNTS_FILE=/srv/live/accounts.live.json` in `.env` and run `docker compose up -d triage`. The mock `data/accounts.json` stays as it is, because the tests use it. Re-run the sync nightly (cron or an n8n schedule) once real accounts are in use; it only reads.

## Check
Approve a renewal in `#triage-approvals`; a Task with `Triage_Key__c` should appear on the account, owned by the CSM. Approving the same request again (or re-running workflow 03) must not create a second Task.
