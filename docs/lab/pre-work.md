# Pre-work: get your machine ready (do this before class)

Plan about **90 to 120 minutes**, mostly downloads. Do it on the computer you will use in class.
Everything here is free. You do not need Salesforce for this lab.

At the end you run one command, the **pre-flight check**, and send the result to your instructor.

## What the class is for
You will run a small support-triage system on your own computer, the way a test server would run it
before production: Docker holds the pieces, Slack and Jira are the real tools it talks to. Then you
build a **single dashboard** that joins tickets from three places (Salesforce-style cases, Jira bugs and
a helpdesk) so one screen shows which customers are hit by which bug and which accounts are at risk. The
tickets are invented sample data that keeps changing, as real traffic would, so you need no Salesforce
account and no real customer data.

| # | What | Why | Time |
|---|---|---|---|
| 1 | Docker Desktop | Runs the lab system on your own computer, like a small test server | 20 to 30 min |
| 2 | Python 3.12+ and the lab packages (includes LangChain) | Runs the tests and the lab code | 15 min |
| 3 | A free Slack workspace of your own | The lab posts a ticket brief here | 15 min |
| 4 | A free Jira Cloud site of your own | Your dashboard links to a bug here | 15 min |
| 5 | A free LangSmith account and key | Shows what your system did, step by step | 10 min |
| 6 | Start the lab once | Downloads everything before class | 20 to 30 min |
| 7 | Pre-flight check | Tells you (and me) whether you are ready | 5 min |

Use **your own** Slack workspace and Jira site. Do not ask for the instructor's, and never share
passwords, tokens or API keys with anyone, including in chat or email.

---

## 1. Docker Desktop

1. Download **Docker Desktop** from https://www.docker.com/products/docker-desktop/ (pick your system; on Windows the AMD64 build for most PCs).
2. **Windows:** run the installer **as administrator** and choose the **all-users** install. Keep **Use WSL 2** ticked. Restart if it asks.
3. Open Docker Desktop and wait until it says the engine is running.
4. Check in a **new** terminal:
   ```
   docker --version
   docker compose version
   ```

**If the installer says "Virtual Machine Platform ... is not enabled":** open PowerShell as administrator, run
`wsl --install --no-distribution`, restart the computer, and run the Docker installer again.
If it still fails, check that virtualization is enabled (Task Manager > Performance > CPU shows
"Virtualization: Enabled"); if it is disabled, it has to be turned on in the BIOS.

You need about 8 GB free disk space and at least 8 GB of RAM is recommended.

## 2. Python and the lab packages

1. Install **Python 3.12 or newer** from https://www.python.org/downloads/ (tick "Add python.exe to PATH" on Windows).
2. In the lab folder your instructor gave you (you also need Claude Code from earlier lessons):
   ```
   python -m venv .venv
   ```
   Activate it: Windows PowerShell `.\.venv\Scripts\Activate.ps1`; Mac/Linux `source .venv/bin/activate`.
   (If PowerShell blocks the script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)
3. Install the packages (this includes LangChain):
   ```
   pip install -r services/triage/requirements.txt
   ```
4. **Windows only:** run `setx PYTHONUTF8 1`, then close and reopen the terminal. Without it some tests fail reading files.
5. Check:
   ```
   python -m pytest -q tests
   ```
   You should see every test pass.

You do not need an AI model key for the pre-work. If the class uses a hosted model, your instructor will say which one.

## 3. Slack (free)

1. Go to https://slack.com, choose **Get started**, and **create a new workspace** (the free plan is enough). Name it something like `yourname-lab`.
2. Create two channels: `lab-requests` and `ask-the-data`.
3. That is all for now. In class you create one small Slack app that posts a ticket brief, so you do not need tokens yet. You must be the owner of the workspace, which is the case when you create it yourself.

## 4. Jira (free)

1. Go to https://www.atlassian.com/software/jira/free and sign up for **Jira**. Choose a site name; your address becomes `https://yourname.atlassian.net`.
2. Create an **API token**: https://id.atlassian.com/manage-profile/security/api-tokens > **Create API token**. Name it `lab`.
   Copy it into your password manager straight away. It is shown only once, and it is a password: never paste it anywhere except where we tell you.
3. Remember which **email** you signed up with. The token only works with that email.

## 5. LangSmith (free)

1. Go to https://smith.langchain.com and sign up. Choose the region nearest to you: it cannot be changed later.
2. Open **Settings**, then **API Keys**, and create a key. Save it in your password manager. You type it into `.env` in class.

## 6. Start the lab once

In the lab folder, with your virtual environment active:
```
python scripts/make_env.py
docker compose pull
docker compose build
docker compose up -d
```
Docker Desktop then asks **"Docker wants to access ... Do you want to share it?"**, once for each folder it needs. Choose **Yes** each time.
The pop-up can hide behind other windows, and until you answer, the terminal looks frozen.

Open http://localhost:8080/healthz: you should see a short answer containing `ok`. Then switch it off until class: `docker compose down`.
Never add `-v`: that deletes the stored data.

## 7. Pre-flight check

From the lab folder, with your virtual environment active:

```
python scripts/preflight.py
```

It checks Python, Docker, free disk space, open ports, internet access to the services we use, and
the lab packages. It prints PASS, WARN or FAIL for each line, with a fix next to every problem.
Warnings are usually fine. **FAIL lines must be fixed**, then run it again. A warning that port 5678 or 8080
is "already in use" is fine if you have the lab running already; otherwise close the other program.

**Optional, recommended:** let it test your Jira and Slack setup too. Set these in the same
terminal window (they last only until you close it), then run the check again:

Windows PowerShell:
```
$env:JIRA_BASE_URL = "https://yourname.atlassian.net"
$env:JIRA_EMAIL = "you@example.com"
$env:JIRA_API_TOKEN = "paste-your-token"
python scripts/preflight.py
```
Mac/Linux: `export JIRA_BASE_URL=...` and so on. The check sends these only to Atlassian,
never prints them, and the Slack token line stays skipped until class.

## Send to your instructor
Copy the **whole output** of the pre-flight check and send it to: `<instructor contact here>`.
It contains no secrets. Do this by: `<date and time here>`.

## Not needed
Salesforce, a Gmail account, a cloud account, a credit card, or any paid plan.

## If something goes wrong
Send the exact error text (not a description) and the pre-flight output. The most common problems:
Docker not running (open Docker Desktop and wait), a terminal opened before Docker was installed
(open a new one), a company or school network blocking Docker's registry, and Windows virtualization
turned off.
