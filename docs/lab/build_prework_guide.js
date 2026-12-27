// Builds docs/lab/Triage-Lab-Pre-work-Guide.docx  (run: node docs/lab/build_prework_guide.js)
// Screenshots live in docs/lab/prework-images/. Edit the text here, then rebuild.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, ShadingType, BorderStyle,
  AlignmentType, LevelFormat, HeadingLevel, ExternalHyperlink, Footer, PageNumber, TableLayoutType,
} = require("docx");

const IMG = path.join(__dirname, "prework-images");
const OUT = path.join(__dirname, "Triage-Lab-Pre-work-Guide.docx");
const FONT = "Arial", TEAL = "0B5D63", MUTE = "5A6670", W = 9746; // A4 with 0.75in margins: 9746 DXA of text width

// ---- building blocks -------------------------------------------------------------------------
const run = (t, o = {}) => new TextRun({ text: t, font: FONT, size: 22, ...o });
function rich(parts) {
  return (Array.isArray(parts) ? parts : [parts]).map((x) => {
    if (typeof x === "string") return run(x);
    if (x.b) return run(x.b, { bold: true });
    if (x.i) return run(x.i, { italics: true });
    if (x.code) return run(x.code, { font: "Consolas", size: 20, shading: { type: ShadingType.CLEAR, fill: "EEF2F2" } });
    if (x.hl) return run(x.hl, { highlight: "yellow", bold: true });
    if (x.link) return new ExternalHyperlink({ link: x.link[1], children: [run(x.link[0], { color: "0B5CAD", underline: {} })] });
    throw new Error("bad part");
  });
}
const p = (parts, o = {}) => new Paragraph({ children: rich(parts), spacing: { after: 120, line: 276 }, ...o });
const h1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: true, children: [new TextRun({ text: t, font: FONT })] });
const h2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text: t, font: FONT })] });
const bullet = (parts) => new Paragraph({ children: rich(parts), numbering: { reference: "bul", level: 0 }, spacing: { after: 70, line: 270 } });

const listRefs = [];
function list() {                       // one numbered list; call the returned function for each step, code blocks may sit in between
  const ref = "steps" + listRefs.length;
  listRefs.push(ref);
  return (parts) => new Paragraph({ children: rich(parts), numbering: { reference: ref, level: 0 }, spacing: { after: 90, line: 270 } });
}
const code = (lines) => (Array.isArray(lines) ? lines : [lines]).map((l, i, a) => new Paragraph({
  children: [new TextRun({ text: l, font: "Consolas", size: 20 })],
  shading: { type: ShadingType.CLEAR, fill: "EEF2F2" }, indent: { left: 480, right: 240 },
  spacing: { before: i === 0 ? 60 : 0, after: i === a.length - 1 ? 140 : 0 }, keepNext: i < a.length - 1,
}));
function box(title, body, fill = "E6F1F1", edge = TEAL) {
  const b = { style: BorderStyle.SINGLE, size: 4, color: "FFFFFF" };
  return new Table({
    width: { size: W, type: WidthType.DXA }, columnWidths: [W], layout: TableLayoutType.FIXED,
    rows: [new TableRow({ cantSplit: true, children: [new TableCell({
      width: { size: W, type: WidthType.DXA }, shading: { type: ShadingType.CLEAR, fill },
      borders: { top: b, bottom: b, right: b, left: { style: BorderStyle.SINGLE, size: 24, color: edge } },
      margins: { top: 100, bottom: 100, left: 180, right: 160 },
      children: [new Paragraph({ children: [run(title, { bold: true })], spacing: { after: 60 } }),
        ...body.map((x) => (x instanceof Paragraph ? x : p(x, { spacing: { after: 60, line: 264 } })))],
    })] })],
  });
}
const gap = () => new Paragraph({ children: [], spacing: { after: 100 } });
function shot(file, widthPx, caption) {
  const png = fs.readFileSync(path.join(IMG, file));
  const w = png.readUInt32BE(16), h = png.readUInt32BE(20);
  return [
    new Paragraph({ alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: 100, after: 40 }, children: [
      new ImageRun({ type: "png", data: png, transformation: { width: widthPx, height: Math.round((widthPx * h) / w) }, altText: { title: caption, description: caption, name: file } })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 160 }, children: [run(caption, { italics: true, size: 18, color: MUTE })] }),
  ];
}
function table(cols, rows) {
  const sum = cols.reduce((a, b) => a + b, 0);
  const bd = { style: BorderStyle.SINGLE, size: 4, color: "C9D3D3" }, borders = { top: bd, bottom: bd, left: bd, right: bd };
  const mk = (cells, head) => new TableRow({ tableHeader: head, cantSplit: true, children: cells.map((c, i) => new TableCell({
    width: { size: cols[i], type: WidthType.DXA }, borders, margins: { top: 70, bottom: 70, left: 110, right: 110 },
    shading: head ? { type: ShadingType.CLEAR, fill: "DCEBEB" } : undefined,
    children: [new Paragraph({ children: head ? [run(c, { bold: true, size: 20 })] : rich(c).map((r) => r), spacing: { after: 0 } })],
  })) });
  return new Table({ width: { size: sum, type: WidthType.DXA }, columnWidths: cols, layout: TableLayoutType.FIXED, rows: rows.map((r, i) => mk(r, i === 0)) });
}
const warn = (title, body) => box(title, body, "FCF1DA", "B9770E");

// ---- content ---------------------------------------------------------------------------------
const body = [];
const add = (...x) => x.flat().forEach((y) => body.push(y));

// Cover and overview
add(
  new Paragraph({ spacing: { before: 400, after: 60 }, children: [run("Triage Lab", { bold: true, size: 56, color: TEAL })] }),
  new Paragraph({ spacing: { after: 240 }, children: [run("Pre-work for Lesson 11: set up your accounts and tools", { size: 30, color: MUTE })] }),
  p(["This guide takes you, screen by screen, through everything to install and sign up for before class. Plan about ", { b: "90 to 120 minutes" },
     ", most of it waiting for downloads. Do it on the computer you will use in class."]),
  p(["It is a warm-up, not a test. Nobody grades it. If a step fails, you will see how it fails and how to read the error, and that is part of the lesson."]),
  box("Four rules, so nothing goes wrong", [
    [{ b: "1. Use your own accounts." }, " Do not ask for the instructor's, and do not share yours."],
    [{ b: "2. A token or key is a password." }, " Never paste one into a chat, an email, a screenshot or a document. Save it in a password manager (or a private note) the moment it appears: most are shown only once."],
    [{ b: "3. Screens change." }, " If a button is named slightly differently from this guide, pick the closest one. Do not enter a credit card anywhere unless this guide says so."],
    [{ b: "4. Stuck?" }, " Send your instructor the exact error text, not a description of it."],
  ]),
  gap(),
  h2("Your checklist"),
  table([500, 4400, 2300, 1300, 1246], [
    ["#", "What", "Needed?", "Time", "Done"],
    ["1", "Docker Desktop", "Required", "20-30 min", "[  ]"],
    ["2", "Python, the lab folder and its packages (includes LangChain)", "Required", "15 min", "[  ]"],
    ["3", "A free Slack workspace of your own", "Required", "15 min", "[  ]"],
    ["4", "A free Jira Cloud site and an API token", "Required", "15 min", "[  ]"],
    ["5", "LangChain and a LangSmith account (LangChain's free viewer)", "Required", "10 min", "[  ]"],
    ["6", "A model account and key (Anthropic Console)", "For the extras", "10 min", "[  ]"],
    ["7", "Salesforce Developer Edition", "Bonus, not needed", "15 min", "[  ]"],
    ["8", "Start the lab stack once (Docker)", "Required", "20-30 min", "[  ]"],
    ["9", "The pre-flight check, sent to your instructor", "Required", "5 min", "[  ]"],
  ]),
  gap(),
  h2("What the class is for"),
  p(["Your company tracks customer problems in three places: Salesforce cases, Jira bugs and an internal helpdesk. Nobody sees all of them together. In class you build one dashboard that joins them: which customers are hit by which bug, which accounts are at risk, which release caused the trouble. The tickets are invented sample data that keeps changing, as real traffic does, so you need no real customer data."]),
  p(["You will run the pieces on your own computer, the way a test server runs before production. Docker holds the pieces, n8n connects them, Slack and Jira are the real tools they talk to, and LangSmith shows you what happened inside. You build with Claude Code, which you already have from earlier lessons."]),
);

// 1 Docker
{
  const s = list();
  add(
    h1("1. Docker Desktop"),
    p(["Docker runs the lab system on your own computer as a set of small, isolated boxes called containers. Companies use the same idea for test and staging servers."]),
    s(["Download ", { b: "Docker Desktop" }, " from ", { link: ["docker.com/products/docker-desktop", "https://www.docker.com/products/docker-desktop/"] }, ". On Windows, most PCs need the AMD64 build."]),
    s([{ b: "Windows:" }, " right-click the installer, choose ", { b: "Run as administrator" }, ", and pick the ", { b: "all-users" }, " install. Keep ", { b: "Use WSL 2" }, " ticked. Restart if it asks."]),
    s(["Open Docker Desktop and wait until it says the engine is running. The first start can take a few minutes."]),
    s(["Open a ", { b: "new" }, " terminal (PowerShell on Windows, Terminal on Mac) and check:"]),
    ...code(["docker --version", "docker compose version"]),
    p(["Both should print a version number. You need about 8 GB of free disk space, and 8 GB of memory is recommended. In class we download roughly 3 GB of images, so a fast connection helps; step 8 downloads them ahead of class and step 9 checks that your network can reach the download sites."]),
    warn("If the installer says \"Virtual Machine Platform is not enabled\"", [
      ["Open PowerShell as administrator, run ", { code: "wsl --install --no-distribution" }, ", restart the computer, and run the Docker installer again."],
      ["Still failing? Task Manager > Performance > CPU should show \"Virtualization: Enabled\". If it says Disabled, it must be switched on in the BIOS. Ask your instructor before changing anything there."],
    ]),
  );
}

// 2 Python
{
  const s = list();
  add(
    h1("2. Python, the lab folder and the packages"),
    s(["Install ", { b: "Python 3.12 or newer" }, " from ", { link: ["python.org/downloads", "https://www.python.org/downloads/"] }, ". On Windows tick ", { b: "Add python.exe to PATH" }, " on the first screen."]),
    s(["Unzip the lab folder your instructor sent (", { code: "2-triage-lab-stack.zip" }, ") somewhere simple, such as Documents, and open a terminal inside it."]),
    s(["Create a private Python environment for the lab and switch it on:"]),
    ...code(["python -m venv .venv", "", "# Windows PowerShell", ".\\.venv\\Scripts\\Activate.ps1", "", "# Mac or Linux", "source .venv/bin/activate"]),
    p([{ i: "If PowerShell refuses to run the activate script, run " }, { code: "Set-ExecutionPolicy -Scope CurrentUser RemoteSigned" }, { i: " once and try again. When it works, your prompt starts with (.venv)." }], { indent: { left: 360 } }),
    s(["Install the lab packages. They include ", { b: "LangChain" }, " and the connectors used in class:"]),
    ...code("pip install -r services/triage/requirements.txt"),
    s([{ b: "Windows only:" }, " run ", { code: "setx PYTHONUTF8 1" }, ", then close and reopen the terminal. Without it, Python can fail reading some data files."]),
    s(["Check that the packages load:"]),
    ...code("python -c \"import mcp, langchain_core, langsmith, fastapi; print('packages ok')\""),
    p(["It should print ", { code: "packages ok" }, ". LangChain is a free Python library. There is nothing to register for it: installing it is all it takes (the optional LangSmith account in step 5 is a separate viewer)."]),
  );
}

// 3 Slack
{
  const s = list();
  add(
    h1("3. Slack (free)"),
    p(["Slack is where the lab posts its ticket brief. You need a workspace you own, so you can add apps to it later."]),
    s(["Go to ", { link: ["slack.com/get-started", "https://slack.com/get-started"] }, ", type your email and choose ", { b: "Continue" }, " (or use Google or Apple)."]),
    s(["Slack emails you a confirmation code. Enter it, then choose to ", { b: "create a new workspace" }, ". Any name works, for example ", { code: "yourname-lab" }, ". The free plan is enough."]),
    s(["Create two channels: ", { code: "lab-requests" }, " and ", { code: "ask-the-data" }, "."]),
    s(["That is all for now. In class you create one small Slack app that posts the ticket brief, so you do not need any token yet."]),
    ...shot("slack-signup.png", 250, "Slack sign-up: start with your email."),
    p([{ b: "A preview of class. " }, "When you create a Slack app, Slack shows a screen like the one below. It offers a command-line tool for developers. You can ignore that: our app is managed through n8n. Click ", { b: "Go to App Settings" }, " instead."]),
    ...shot("slack-app-created.png", 300, "Slack's \"app is ready\" screen, seen in class. Ignore the Slack CLI steps."),
  );
}

// 4 Jira
{
  const s = list();
  add(
    h1("4. Jira Cloud (free)"),
    p(["Jira is where engineers track bugs. In class, your dashboard links to a bug in your own site. The free plan allows up to 10 users and needs no credit card."]),
    s(["Go to ", { link: ["atlassian.com/software/jira/free", "https://www.atlassian.com/software/jira/free"] }, " and sign up with your email (or Google, Microsoft, Apple). Atlassian emails you a confirmation link."]),
    s(["Choose a site name. Your address becomes ", { code: "https://yourname.atlassian.net" }, ". Write it down."]),
    s(["If Jira asks what kind of work you do or which template to start from, choose a ", { b: "software development" }, " one (Kanban is fine). It includes the ", { b: "Bug" }, " issue type the lab uses. A business or operations template may not."]),
    ...shot("jira-signup.png", 250, "Jira sign-up: free for up to 10 users."),
    s(["Create an ", { b: "API token" }, ": open ", { link: ["id.atlassian.com/manage-profile/security/api-tokens", "https://id.atlassian.com/manage-profile/security/api-tokens"] }, " and click ", { b: "Create API token" }, ". Name it ", { code: "lab" }, ". If Atlassian offers a version \"with scopes\", choose the plain one; the lab uses the plain token."]),
    s(["Copy the token into your password manager ", { b: "right away" }, ". It is shown once, and it works like your password."]),
    s(["Remember the ", { b: "email" }, " you signed up with. The token works only together with that email."]),
    warn("Never paste the token anywhere except where we say", [
      ["The optional test in step 9 uses it, on your own computer. Do not put it in chat, email or a document."],
    ]),
  );
}

// 5 LangChain / LangSmith
{
  const s = list();
  add(
    h1("5. LangChain and LangSmith"),
    p([{ b: "LangChain" }, " is the Python library you installed in step 2. It needs no account. ", { b: "LangSmith" }, " is LangChain's website for watching what your system does: every step of every request, with the time and cost, in a timeline. It is free to start, and in class you use it to trace and score the lab system."]),
    s(["Go to ", { link: ["smith.langchain.com", "https://smith.langchain.com/"] }, ", choose ", { b: "Sign Up" }, ", and pick your data region. ", { b: "It cannot be changed later" }, ", so choose the one nearest to you."]),
    s(["Sign up with Google or GitHub, or with an email and password. LangSmith emails you a confirmation link."]),
    s(["Open ", { b: "Settings" }, " and then ", { b: "API Keys" }, ", and create a key. Save it in your password manager."]),
    ...shot("langsmith-signup.png", 250, "LangSmith sign-up: choose a region first."),
    p(["Save the key in your password manager. In class you put it in your own ", { code: ".env" }, " file (step 8 creates that file) and each request then appears in LangSmith. The free Developer plan allows 5,000 traces a month and needs no credit card."]),
  );
}

// 6 Anthropic
{
  const s = list();
  add(
    h1("6. A model account and key (Anthropic Console)"),
    p([{ i: "You may already have a Claude Console account from an earlier lesson. If so, you only need to create a new key (step 3 below)." }]),
    p(["The five class steps run without this key. You need it for the extras, where an AI model reads the tickets through LangChain. The model needs an API key from its provider. We use Claude, and the account lives in the Claude Console. This is separate from any chat subscription you may have."]),
    s(["Go to ", { link: ["platform.claude.com/login", "https://platform.claude.com/login"] }, ". Continue with Google or with your email, and follow the prompts to create the account and a workspace name."]),
    s(["Open the ", { b: "API keys" }, " page from the Console's Settings and click ", { b: "Create Key" }, ". Name it ", { code: "lab" }, "."]),
    s(["Copy the key (it starts with ", { code: "sk-ant-" }, ") into your password manager immediately. You cannot view it again later."]),
    s(["The API is pay-as-you-go. Open the Console's billing page and add a small amount of prepaid credit when asked, and set a low spending limit if the page offers one. The lab's sample data should cost only a few cents; ask your instructor what amount to add and check the usage page afterwards."]),
    ...shot("anthropic-console.png", 250, "The Claude Console sign-in page."),
    p([{ i: "Without a key the lab uses a simple built-in practice model, so you can finish every class step." }]),
  );
}

// 7 Salesforce
{
  const s = list();
  add(
    h1("7. Bonus: Salesforce Developer Edition"),
    box("Not required", [
      ["The class works fully without Salesforce, because Salesforce is one of the three ticket sources and we give you its sample data. Do this only if you are curious how real Salesforce looks from the inside."],
    ], "E4F2E7", "2D6A3E"),
    gap(),
    s(["Open ", { link: ["developer.salesforce.com/free-trials", "https://developer.salesforce.com/free-trials?hl=en-US"] }, " and choose ", { b: "Developer Edition" }, ". (A direct sign-up link sometimes shows \"404\"; this page has been working.)"]),
    s(["Fill in the short form with your name, email and country. You pick a username that looks like an email address; it only needs to be unique and is not your real email."]),
    s(["Salesforce emails you a verification link. Open it, set a password, and note the address of your org (it looks like ", { code: "yourorg.develop.my.salesforce.com" }, ")."]),
    ...shot("salesforce-free-trial.png", 250, "Salesforce's Developer Edition page."),
    p(["Log in now and then, because free developer orgs can be closed when they are not used. Salesforce does not need to be connected to anything before class."]),
  );
}

// 8 Stack
{
  const s = list();
  add(
    h1("8. Start the lab stack once"),
    p(["This runs the whole system on your computer: a database, n8n, and the triage service. Doing it once now means class starts with everything already downloaded, and you will have seen it work."]),
    s(["In the lab folder, with the environment switched on, create your private settings file:"]),
    ...code("python scripts/make_env.py"),
    p([{ i: "It writes a file called " }, { code: ".env" }, { i: " with fresh random passwords. Nothing is printed and nothing is shared. Keep the file private. Later you add your LangSmith key to it yourself." }], { indent: { left: 360 } }),
    s(["Download and build everything (about 3 GB; this is the long wait, and it can run while you do something else):"]),
    ...code(["docker compose pull", "docker compose build"]),
    s(["Start it and check that the service answers:"]),
    ...code(["docker compose up -d", "curl http://localhost:8080/healthz"]),
    warn("Docker asks: \"Do you want to share it?\"", [
      ["The first start asks for permission to use a few folders inside the lab folder. Choose Yes each time. The pop-up can hide behind other windows, and until you answer, the terminal looks frozen."],
    ]),
    p(["You should see a short answer containing ", { code: "ok" }, ". On Windows PowerShell, if ", { code: "curl" }, " complains, open ", { code: "http://localhost:8080/healthz" }, " in your browser instead. You can also open Docker Desktop and see the containers running."]),
    s(["Switch it off again until class (your files and data are kept):"]),
    ...code("docker compose down"),
    warn("If a port is already in use", [
      ["Another program is using port 5678 or 8080. Close it, or tell your instructor which one. Never use ", { code: "docker compose down -v" }, ": the ", { code: "-v" }, " deletes the stored data."],
    ]),
  );
}

// 9 Pre-flight
{
  const s = list();
  add(
    h1("9. The pre-flight check"),
    p(["One command checks your whole setup: Python, Docker, free disk space, open ports, internet access to the sites we use and the lab packages. It prints PASS, WARN or FAIL for each line, with a fix next to every problem. It changes nothing and its output contains no secrets."]),
    s(["In the lab folder, with the environment switched on (your prompt starts with ", { code: "(.venv)" }, "), run:"]),
    ...code("python scripts/preflight.py"),
    s(["Fix every ", { b: "FAIL" }, " line and run it again. Warnings are usually fine. A warning that port 5678 or 8080 is \"already in use\" is fine if the lab is already running on your computer; otherwise close the other program."]),
    s(["Copy the ", { b: "whole output" }, " and send it to ", { hl: "[instructor contact]" }, " by ", { hl: "[date and time]" }, "."]),
    h2("Optional: let it test your Jira account too"),
    p(["Set these in the same terminal window (they last only until you close it), then run the check again. The values are sent only to Atlassian and are never printed."]),
    ...code(["# Windows PowerShell", "$env:JIRA_BASE_URL = \"https://yourname.atlassian.net\"", "$env:JIRA_EMAIL = \"you@example.com\"", "$env:JIRA_API_TOKEN = \"paste-your-token\"", "python scripts/preflight.py", "", "# Mac or Linux: use  export NAME=value  for the same three names"]),
    h2("If something goes wrong"),
    bullet([{ b: "Docker not running:" }, " open Docker Desktop and wait for the engine to start."]),
    bullet([{ b: "A command is \"not found\" right after installing:" }, " close the terminal and open a new one."]),
    bullet([{ b: "A school or company network blocks downloads:" }, " try another network and tell your instructor."]),
    bullet([{ b: "Windows virtualization is off:" }, " see the box in step 1."]),
    bullet(["Anything else: send the exact error text and your pre-flight output."]),
  );
}

// Appendix A
add(
  h1("Optional: explore the sample data before class"),
  p(["If you want to do more than the pre-flight, the lab folder already contains the invented tickets you will work with. Nothing here is required, and there are no right answers to hand in. It is a head start for planning your dashboard."]),
  h2("What is in the folder"),
  table([4300, 5446], [
    ["Where", "What it holds"],
    [[{ code: "data/tickets/salesforce_cases.json" }], "Customer cases, in Salesforce's own format"],
    [[{ code: "data/tickets/jira_issues.json" }], "Engineering bugs and issues, in Jira's format, with the feature area and the release each bug appeared in"],
    [[{ code: "data/tickets/helpdesk_tickets.json" }], "An internal helpdesk export, in a third format"],
    [[{ code: "data/accounts.json" }], "The customers: tier, yearly revenue, renewal date, who looks after them"],
    [[{ code: "docs/student-brief.md" }], "The longer dashboard assignment, to read in advance"],
    [[{ code: "scripts/simulate_events.py" }], "Plays new and changing tickets into the data, like live traffic"],
  ]),
  gap(),
  h2("Things worth a look"),
  bullet(["Open one file from each system. The same kind of fact (who reported it, how urgent, how it ends) is written three different ways. What would you need to decide to put them on one screen?"]),
  bullet(["Choose a customer and try to find everything about them in all three files. Which field lets you match them in each one?"]),
  bullet(["Sketch, on paper, the dashboard you would want. Who is it for: a support agent, an engineer, a manager? What is the first thing they should see?"]),
  bullet(["Run ", { code: "python scripts/simulate_events.py --step" }, " a few times and watch new files appear under ", { code: "data/live/incoming" }, ". How would your dashboard notice a change? Run ", { code: "--reset" }, " to start over."]),
  bullet(["Read ", { code: "docs/student-brief.md" }, " and the Lesson 11 deck, which your instructor sends with this guide."]),
  gap(),
  h2("Words you will hear in class"),
  table([2300, 7446], [
    ["Word", "Meaning"],
    ["Container / Docker", "A small isolated box that runs one program with everything it needs. Docker runs many of them side by side."],
    ["n8n", "A visual tool that connects services: \"when this arrives, do that\"."],
    ["API token / key", "A password a program uses to talk to a service. Keep it secret."],
    ["MCP", "A standard way to let an AI tool read data from another system, here the three ticket systems."],
    ["LangChain", "A Python library for building programs around a language model."],
    ["LangSmith", "LangChain's viewer: a timeline of what your chains sent and received."],
    ["Staging", "A test copy of the system that works like production, with safe data."],
  ]),
);

const NUM = (ref) => ({ reference: ref, levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 360 } } } }] });
const doc = new Document({
  creator: "Triage Lab", title: "Triage Lab pre-work", description: "Accounts and tools to set up before Lesson 11",
  styles: {
    default: { document: { run: { font: FONT, size: 22 } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 36, bold: true, color: TEAL }, paragraph: { spacing: { before: 240, after: 160 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 26, bold: true, color: "1F2A44" }, paragraph: { spacing: { before: 220, after: 100 }, keepNext: true, outlineLevel: 1 } },
    ],
  },
  numbering: { config: [
    { reference: "bul", levels: [{ level: 0, format: LevelFormat.BULLET, text: "\u2022", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 300 } } } }] },
    ...listRefs.map(NUM),
  ] },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1080, bottom: 1080, left: 1080, right: 1080 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [run("Triage Lab pre-work   |   page ", { size: 18, color: MUTE }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 18, color: MUTE })] })] }) },
    children: body,
  }],
});
Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(OUT, buf); console.log("wrote", OUT, buf.length, "bytes"); });
