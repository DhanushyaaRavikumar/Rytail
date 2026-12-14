# AWS Cost Governance Dashboard

A local, read-only dashboard that shows **which environment → AWS account → service → individual resource** is
generating your AWS cost, how well that cost is **tagged, categorised and budgeted**, with automated 6-hourly alerts
and 12-hourly management reports by e-mail.

* **Web dashboard:** React + TypeScript + Tailwind + shadcn/ui (in `web/`), served by a small read-only
  **FastAPI** server (`costgov/api.py`) on `http://localhost:8501`. The classic **Streamlit** dashboard (`app.py`) is
  kept and still works (`run_streamlit.bat`, port 8502).
* **Python + Boto3 + Pandas + SQLite** for collection, analysis, alerts and reports. It runs on a Windows PC or server
  you control.
* **Nothing is deployed to AWS.** No Lambda, S3, Glue, Athena, QuickSight or CUR. It only makes **read-only** calls to
  Cost Explorer, AWS Budgets and AWS Organizations.
* **One read-only IAM user in the Organizations management account** (AWS CLI profile `costgov`). No cross-account
  roles: Cost Explorer and Budgets in the management account already see every member account.
* **Demo mode** (default) lets you explore every screen with synthetic data before connecting AWS. Every page shows a
  **DEMO** or **LIVE** badge, and demo mode adds the banner "Demo data, not real costs". Live mode never loads demo
  data: with an empty database it shows "No data yet: run backfill".
* History is stored locally in SQLite (`data/costgov.db`), so it grows beyond what AWS keeps at resource level.

## 0. Quick start (PowerShell)

Requirements: **Python 3.10+**, **Node.js 20+** (LTS, from <https://nodejs.org/>, only needed to build the web UI) and
the **system-wide AWS CLI v2** (for storing credentials; see §4.3).

```powershell
cd C:\path\to\aws-cost-governance
.\setup_windows.bat          # venv + pip install + npm ci + npm run build (warns clearly if Node is missing)
.\run_dashboard.bat          # builds web\dist if missing, then serves http://localhost:8501
```

It opens in **demo mode**. Other commands:

```powershell
.\run_streamlit.bat                                   # classic Streamlit dashboard on http://localhost:8502
.\venv\Scripts\python.exe run_monitor.py set-mode live   # or: set-mode demo
```

`set-mode` changes only the `mode` key in `config.json` and writes UTF-8 without a BOM. `config.json` is also read
correctly if an editor such as Notepad saved it with a BOM.

### Web dashboard pages

| Page | What it shows |
|---|---|
| Overview | Month to date, month-end forecast, change vs last month, budget used, open alerts, daily trend (today marked *partial*, anomaly dots), Production vs Non-Production, top services, cost by account, recent alerts |
| Accounts | Every account with environment, the classification rule, the trend sparkline and the change; click an account for its drill-down (services, resources, trend) |
| Services | Top services with trend sparklines, stacked daily trend, **By region** tab |
| Resources | Top resources incl. **“(no resource ID)”**, the 14-day AWS limit, attribution coverage per service |
| Governance | Tabs: tag coverage per key/account, untagged spend, Cost Categories, Budgets (AWS Budgets and optional **local targets**) |
| Alerts | Current alerts and the stored alert history, each with a severity badge (searchable, CSV export) |
| Data health | **Reconciliation** card, last fetch time and the ~24 h refresh note, resource history range and gaps, services with no resource data, run history |
| Settings | Read-only view of the configuration (secrets are never sent to the browser: only "password set: yes/no") |

The top bar has date presets (7d / 14d / MTD / last month / 90d, or a custom UTC range), account and environment
filters, **Fetch latest data** with progress, the LIVE/DEMO badge, a light/dark toggle and an **Excel** export. Every
chart has a table fallback for screen readers, tables paginate above 100 rows and export to CSV.

Tag, region, resource and Cost Category views are labelled **"slices of the same total, do not add them together"**:
each one splits the same spend a different way.

---

## 0b. Rytail billing dashboard (Streamlit, `billing_app.py`)

A separate, simpler billing view for Streamlit Community Cloud: **Overall cost (incl. tax)**, **Net cost (before
tax)**, **MoM growth**, monthly trend, **Project Cost Breakdown** (one project = one AWS account; click a bar to see
its services), **AWS Budgets status** (Production / Non-Production), plus *Monthly Trends*, *Daily Cost* and *Cost by
Service* pages and filters (Project, Service, Month, Year, Date). Amounts are in USD, as AWS bills them.

It reads Cost Explorer live (no local database for costs), cached for 6 hours for all viewers. Tax = the Cost
Explorer service "Tax"; credits and refunds are excluded. MoM growth compares the last two **complete** months.

**Run locally (demo data and no login when there is no `.streamlit/secrets.toml`):** `.\run_billing.bat`
(http://localhost:8503).

### Login (username + password)
* Users are stored in a hosted **Postgres** database (`[auth] database_url`). Streamlit Cloud deletes local files on
  restart, so a free hosted database is required: create a project on <https://neon.tech> (free, not paused for
  inactivity), copy its connection string and paste it as `database_url`.
* **Without an e-mail server (no `[smtp]`):** set `[auth] admin_password`; the admin signs in with it straight away.
  On **Users** the admin creates people with a temporary password (and can reset it); everyone changes it under
  **My account**. *Forgot password* then says "ask your administrator". `admin_password` is used only while the admin
  has no password yet, so changing it later in the app is kept.
* **With `[smtp]` and `app_url`:** the admin can be created **without a password** and uses **Forgot password**;
  new users get an invitation e-mail instead of a temporary password.
* Admins add people on the **Users** page; each new user gets an e-mail link (valid 48 h) to set their own password.
  Everyone can change their password on **My account**.
* **Forgot password** e-mails a one-time link (valid 30 minutes) to the address on the account. The page answers the
  same whether or not the account exists. 5 wrong passwords lock the account for 15 minutes.
* Passwords are stored only as salted scrypt hashes. The e-mails are sent through `[smtp]` (Gmail / Google Workspace
  needs an *App Password*; Microsoft 365 needs SMTP AUTH enabled for the mailbox). `app_url` must be the app's address.
* Refreshing the browser tab signs you out (Streamlit keeps the login per browser session).
* If `[aws]` is set but `[auth]` is not, the app refuses to show costs.

### $150 alerts per environment (AWS Budgets)
AWS sends these e-mails itself, 24/7, even when nobody has the dashboard open. In the **management** account:
1. Billing and Cost Management → **Budgets** → **Create budget** → *Customize (advanced)* → **Cost budget** → Next.
2. Name `Production`; Period **Monthly**; **Recurring**; **Fixed**; amount **150**.
3. Budget scope → *Filter specific AWS cost dimensions* → **Linked account** → select the production account(s).
   (In a single, non-Organizations account, leave the scope as *All AWS services*.)
4. Alerts: add **Actual 80 %**, **Actual 100 %** and **Forecasted 100 %**, each with the e-mail addresses to notify.
5. Create. Repeat with name `Non-Production` and the other accounts.

The dashboard reads the budgets (`budgets:ViewBudget`, already in `iam_policy.json`) and shows a card per budget, plus
a red banner over $150 and an amber banner from 80 %.

### Daily Teams message (every evening)
`.github/workflows/daily-teams-report.yml` (at the repository root) runs `daily_teams_report.py` at **19:00 IST**
(13:30 UTC; GitHub may start it a few minutes late). The message shows **yesterday's full-day spend** (today's Cost
Explorer data is still incomplete in the evening), the change vs the day before, Production / Non-Production for the
day, month-to-date per environment against $150, and the top 5 services. Costs about $0.01–0.03 a day.

1. Teams → the channel → **⋯ → Workflows** → template **"Post to a channel when a webhook request is received"** →
   choose team and channel → **Add workflow** → copy the URL.
2. GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**:
   `TEAMS_WEBHOOK_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (the same read-only key).
3. Optional, on the **Variables** tab: `PRODUCTION_ACCOUNT_IDS` (comma-separated; otherwise accounts named *prod* are
   Production), `BUDGET_LIMIT` (default 150), `APP_URL` (adds an "Open dashboard" button).
4. **Actions → Daily Teams cost report → Run workflow** to test now.

Test the message without AWS or Teams: `.\venv\Scripts\python.exe daily_teams_report.py --demo --dry-run`.

### Deploy / secrets
Main file path on Streamlit Cloud: `aws-cost-governance/billing_app.py`. Paste `.streamlit/secrets.toml.example`
with real values into the app's **Settings → Secrets** (`app_url`, `[auth]`, `[smtp]`, `[aws]`). Never commit real
values; `.streamlit/secrets.toml` is git-ignored.

## 1. Read this first: AWS data limits (the dashboard shows them too)

| Fact | What it means for you |
|---|---|
| **Cost Explorer refreshes at least once every 24 hours** ([AWS docs](https://docs.aws.amazon.com/cost-management/latest/userguide/ce-enable.html)); some data can arrive later | Polling every 6 hours does **not** give new billing data every 6 hours. Many runs see unchanged numbers. The app records whether a fetch actually changed anything ("Data last changed" in the sidebar, `data_changed` in the run history). |
| Today's (UTC) usage is partial; the last 1–2 days are restated | Alerts and KPIs use the **latest complete UTC day**, never today. Every run re-fetches the last 3 days and replaces them. All date maths uses UTC. |
| **Resource-level data exists only for the last 14 days** and must be enabled per service | The dashboard keeps every day it has fetched, so resource history builds up from the day you start. It can never back-fill older resource detail (see §2). |
| Not every service reports resource IDs | Cost without a resource ID is shown as **“(no resource ID)”**; a coverage table shows how much of each service is attributed. |
| Cost Explorer API calls are **billed $0.01 per paginated request** (GetTags and the list calls included; AWS Budgets and Organizations reads are free) | A typical run is ~10–40 requests (one per tracked tag key, one per Cost Category, up to `resource_services_top_n` resource queries). Resource queries are skipped when nothing changed (`resource_refresh_hours`); tag discovery and the Cost Category list run at most once per 24h. Expect roughly **$1–3/day** at 4 runs/day. |
| Credits and refunds | Excluded by default (so you see real usage). Set `aws.include_credits_refunds` (or tick “Include credits & refunds” in the Streamlit sidebar) to match net invoices. |
| **Reconciliation** | After every fetch the app makes **one extra** `GetCostAndUsage` call per window with **no GroupBy** (same metric, same Credit/Refund filter) and compares each day's AWS total with the sum of the stored rows. A difference above **$0.01** or **0.5 %** produces a warning. The *Data health* page shows the totals, the filters used, and the steps to check one day in the Cost Explorer console. Today (UTC) is marked *partial* everywhere. |
| Re-fetching | Each stored row is unique per (date, account, service / region / resource / tag value / category value, metric). A re-fetch **replaces** rows, so fetching the same window twice gives identical totals (a test checks this). |

The dashboard, e-mails and README all carry this latency notice on purpose – management should not read a 6-hour
check as a 6-hour-fresh bill.

---

## 2. What data exists, and from when

| Data | Source API | How far back AWS has it | What the app stores |
|---|---|---|---|
| Daily cost by account / service / region | `ce:GetCostAndUsage` | ~13 months (up to 38 months if *multi-year data* is enabled in Cost Management preferences) | `aws.backfill_days` on the first fetch (default 90), then the last `refresh_days` every run |
| Daily cost by **resource** | `ce:GetCostAndUsageWithResources` | **Last 14 days only**, and only for services you enabled (§4.3); can take up to 48 h after enabling | Every day it ever fetched (`cost_resource_daily`) – history grows from the day you start |
| Cost by **tag** (`cost_tag_daily`) | `ce:GetCostAndUsage` GroupBy TAG + LINKED_ACCOUNT | Only from when the tag key was **activated** as a cost allocation tag (AWS offers a one-off backfill of up to 12 months on the *Cost allocation tags* page) | Same window as service cost; a newly tracked key gets a backfill |
| Cost by **Cost Category** (`cost_category_daily`) | `ce:GetCostAndUsage` GroupBy COST_CATEGORY | From the category's effective start month | Same window as service cost |
| **AWS Budgets** (`budgets_snapshot`) | `budgets:ViewBudget` (DescribeBudgets) | Current period only: limit, actual, forecast | One snapshot per day |
| Account names | `organizations:ListAccounts` | Current | Refreshed each run |

**Older resource-level history** (before you started the app, or beyond 14 days) exists only in the
**Cost and Usage Report (CUR 2.0)**: Billing → *Data Exports* → a CUR 2.0 export to S3, queried with Athena. That
requires deploying AWS resources and is **not implemented** here by design. The *Resource-Level Analysis* page shows the
oldest and newest stored resource day and any gaps (days the app was not running).

---

## 3. What you get (classic Streamlit dashboard)

The web dashboard pages are listed in §0. The Streamlit app keeps its original sections:

| # | Dashboard section | Answers |
|---|---|---|
| 1 | Executive Overview | MTD, run-rate forecast, latest complete day, budget use (and its source), Prod vs Non-Prod, top accounts/services, open anomalies, **drill-down Environment → Account → Service → Resource** |
| 2 / 3 | Production / Non-Production Cost | Same view restricted to one environment |
| 4 | Account-Level Analysis | Spend per account, account × service heatmap, trends, change vs 7-day average |
| 5 | Service-Level Analysis | Top 20 services, service explorer, **region-wise spending** |
| 6 | Resource-Level Analysis | Top 20 resources, biggest movers, attribution coverage, stored history range + gaps, services with no resource data |
| 7 | Cost Trends | Daily / weekly / monthly by environment, account, service or region |
| 8 | Cost Anomalies | Org / service / resource-level increases vs each item's own baseline, inspector, alert history |
| 9 | Budget & Governance | AWS Budgets (source of truth), optional local targets, pace chart, **Production/Non-Production classification** with the rule that decided it |
| 10 | **Governance** | Tag coverage % per key and per account, top untagged spend, Cost Category split (incl. “(uncategorized)”), budget vs actual vs forecast, tag keys known to Cost Explorer |
| 11 | Email Notifications | SMTP, recipients, thresholds, preview/send/test, scheduler status, e-mail log |
| 12 | Reports & Exports | CSV/Excel for every dataset, management workbook (incl. a *Governance* sheet), 12-hour HTML report, run history |

The header shows the **cost metric** and **currency** in use. Currency comes from the `Unit` field Cost Explorer returns
(not a hard-coded `$`).

**Production vs Non-Production** is decided per account, first match wins, and the rule is shown next to each account:
1. **override** – `classification.account_overrides`
2. **env-tag** – the dominant value of tag `governance.environment_tag_key` (default `env`) on that account's cost
   over the last 30 days, matched against `governance.environment_tag_values`
3. **name-rule** – account name contains a whole word from `classification.production_keywords`
4. **default** – `classification.default_environment`

**Alerts** (6-hourly e-mail, deduplicated): org / service / resource anomalies, **budget ≥ warn % / critical %**
(AWS Budgets, plus any non-zero local targets) and **tag coverage below `tag_coverage_min_pct`** (critical below half of it).

---

## 4. Setup: management account, console settings, this PC

### 4.1 Create ONE read-only IAM user in the Organizations **management** account
1. Sign in to the **management (payer) account**. IAM → Policies → Create policy → JSON → paste **`iam_policy.json`** →
   name it `CostGovernanceReadOnly`.
2. IAM → Users → Create user `costgov-reader` (no console access) → attach only that policy.
3. User → Security credentials → Create access key → *Application running outside AWS* → download it.

The policy allows exactly these read-only actions (Resource `*`):

| Action | Used for |
|---|---|
| `ce:GetCostAndUsage` | Daily cost by account, service, region, tag, Cost Category |
| `ce:GetCostAndUsageWithResources` | Daily cost per resource (last 14 days) |
| `ce:GetDimensionValues` | Account list fallback when Organizations is not allowed |
| `ce:GetTags` | Discover tag keys present in cost data |
| `ce:GetCostCategories` | Cost Category values |
| `ce:ListCostAllocationTags` | Which tag keys are Active / Inactive |
| `ce:ListCostCategoryDefinitions` | Which Cost Categories exist |
| `budgets:ViewBudget` | DescribeBudgets: limits, actual and forecast spend |
| `organizations:ListAccounts` | Account names and count |
| `organizations:DescribeOrganization` | Confirms the credentials are from the management account |

Nothing can be created, changed or deleted. `sts:GetCallerIdentity` needs no permission. No `sts:AssumeRole` and no
roles in member accounts are needed.

### 4.2 Billing console settings (management account)
* **Cost Explorer**: Billing and Cost Management → Cost Explorer → *Launch* (first time only; data takes ~24 h).
* **Resource-level daily data**: Billing and Cost Management → *Cost Management preferences* → **Resource-level data at
  daily granularity** → choose the services you need (EC2, RDS, S3, Lambda, …). Each enabled service increases the
  Cost Explorer bill slightly; wait up to 48 h. `test-aws` reports whether it is enabled.
* **Cost allocation tags**: Billing → *Cost allocation tags* → select your keys (e.g. `env`, `team`, `cost-center`) →
  **Activate**. Tags appear in Cost Explorer only after activation (up to 24 h). Optionally request a backfill.
  Put the keys in `governance.tag_keys`.
* **Cost Categories** (optional): Billing → *Cost Categories* → create e.g. “Business Unit” with rules by account or
  tag. Costs that match no rule appear as **“(uncategorized)”**. With none defined, the Governance page says so.
* **Per-account budgets**: Billing → *Budgets* → create a **Cost budget** per member account (filter *Linked account*)
  plus an organisation budget. The app warns when only org-level budgets exist. `config.json` budgets are **0 / empty
  by default**. A value is used only when you set it explicitly to a non-zero amount, and it is always labelled
  **"local target"** next to the AWS Budgets rows.

### 4.3 Store the credentials on this PC (they are never saved by the app)
Use the **system-wide AWS CLI v2** (install it once from
<https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html>; it is not a Python package of this
project and is not in `requirements.txt`):
```powershell
aws --version          # should print aws-cli/2.x
aws configure --profile costgov
```
Enter the access key ID, secret, region `us-east-1`, output `json`. They are saved in
`%USERPROFILE%\.aws\credentials`, which the scheduled tasks read too. Cost Explorer and Budgets clients are always
pinned to `us-east-1`.

### 4.4 Test, then fetch
```powershell
.\venv\Scripts\python.exe run_monitor.py test-aws --profile costgov
```
Prints `PASS`/`FAIL` per check: `sts:GetCallerIdentity`, `ce:GetCostAndUsage`, `organizations:DescribeOrganization`
(management account?), `organizations:ListAccounts` (count), `ce:GetTags`, `ce:ListCostAllocationTags`,
`ce:ListCostCategoryDefinitions`, `budgets:DescribeBudgets`, and a 2-day `ce:GetCostAndUsageWithResources` probe
(resource data enabled?). On AccessDenied it names the exact IAM action to add. Exit code 0 only if all pass.
The test costs about $0.05 in Cost Explorer requests.

### 4.5 First live backfill
```powershell
.\venv\Scripts\python.exe run_monitor.py set-mode live
.\venv\Scripts\python.exe run_monitor.py test-aws --profile costgov
.\venv\Scripts\python.exe run_monitor.py backfill --profile costgov
.\run_dashboard.bat
```
Then open *Data health* and check that the Reconciliation card says the totals match. Later fetches run on the
schedule (§6) or with **Fetch latest data** in the top bar (one fetch at a time).

---

## 5. E-mail notifications

*Email Notifications → SMTP & recipients*: host, port, security, username, from-address, recipients per schedule.

| Provider | Host | Port | Security |
|---|---|---|---|
| Microsoft 365 | `smtp.office365.com` | 587 | starttls (SMTP AUTH must be enabled for the mailbox) |
| Gmail / Workspace | `smtp.gmail.com` | 587 | starttls (use an **app password**) |
| Internal relay | your relay | 25 / 587 | none / starttls |

**Password:** `setx COSTGOV_SMTP_PASSWORD "your-password"` (open a new terminal afterwards). A password typed into the
page is stored **in plain text** in `config.json`.

* **Every 6 hours** – new alerts only (never repeated): service / account / resource increases, budget threshold
  crossings, tag coverage below threshold. No e-mail if nothing is new (switchable).
* **Every 12 hours** – overall spend, Prod vs Non-Prod, accounts, top 10 services, top 20 resources, budgets,
  anomalies, recommendations, a **Governance** block (tag coverage, top untagged, Cost Category split, budget vs actual
  vs forecast) and an Excel attachment. The heading shows the cost metric and currency.
* If a scheduled fetch fails, recipients get one “MONITORING FAILED” e-mail per 12 h.

---

## 6. Automated monitoring with Windows Task Scheduler

1. Switch to **Live** mode and confirm a manual fetch works (scheduled jobs **refuse to run in demo mode**).
2. Double-click **`install_scheduled_tasks.bat`**. It creates:
   * `AWS Cost Governance - 6h Alerts` → `run_monitor.bat alerts` at 00:05, 06:05, 12:05, 18:05
   * `AWS Cost Governance - 12h Report` → `run_monitor.bat report` at 06:30 and 18:30 (reuses the earlier fetch)
3. Test: `schtasks /Run /TN "AWS Cost Governance - 6h Alerts"`, then read `logs\task_output.log` and `logs\monitor.log`.
4. Remove with `remove_scheduled_tasks.bat`.

Tasks run while you are logged on and catch up after sleep. To run logged off: Task → Properties → *Run whether user is
logged on or not*, or use an always-on server.

---

## 7. Configuration reference (`config.json`, editable in the app)

| Key | Default | Meaning |
|---|---|---|
| `mode` | `demo` | `demo` or `live` |
| `aws.profile` | `costgov` | AWS CLI profile (blank = default credential chain); `--profile` on the CLI overrides it |
| `aws.region` | `us-east-1` | Session region (CE and Budgets are always pinned to `us-east-1`) |
| `aws.metric` | `UnblendedCost` | One of `UnblendedCost`, `NetUnblendedCost`, `AmortizedCost`, `NetAmortizedCost`. Validated at start-up. **Changing it forces a clean backfill**: rows of the old metric are deleted (stored resource rows are moved to an archive table, because AWS cannot re-supply them). Each stored row records its metric. |
| `aws.use_organizations` | `true` | Read account names via Organizations |
| `aws.backfill_days` | 90 | History pulled on the first fetch (max ~420) |
| `aws.refresh_days` | 3 | Days re-fetched each run (covers AWS restatements) |
| `aws.resource_services_top_n` | 25 | Max services queried for resource detail per fetch (each is a billed request) |
| `aws.resource_min_service_cost` | 1.0 | Skip resource queries for services below this daily cost |
| `aws.resource_refresh_hours` | 24 | Skip resource queries if nothing changed and last fetched more recently |
| `aws.include_credits_refunds` | `false` | Include Credit/Refund record types |
| `aws.request_pause_seconds` | 0.3 | Pause between API calls |
| `classification.*` | | Production keywords, default environment, per-account overrides |
| `governance.tag_keys` | `[]` | Cost allocation tag keys to track (must be activated) |
| `governance.environment_tag_key` | `env` | Tag used by classification rule 2 (always tracked) |
| `governance.environment_tag_values` | prod/dev lists | Exact, case-insensitive tag values for Production / Non-Production |
| `governance.tag_coverage_min_pct` | 80 | Alert when tagged cost / total cost is below this |
| `governance.max_cost_categories` | 10 | Max Cost Categories queried per run (one billed request each) |
| `governance.use_aws_budgets` | `true` | Read AWS Budgets (source of truth); `false` = local targets only |
| `budgets.organization_monthly` / `budgets.environment_monthly` | `0` / `{}` | Optional **local targets**, used only when non-zero and shown as "local target" |
| `budgets.warning_pct` / `critical_pct` | | Thresholds for AWS budgets and local targets |
| `thresholds.*` | | Anomaly thresholds |
| `email.*` | | SMTP, recipients, options |

Environment variables: `COSTGOV_SMTP_PASSWORD`, `COSTGOV_CONFIG`, `COSTGOV_DATA_DIR`, `COSTGOV_LOG_DIR`,
`COSTGOV_PORT` (web dashboard port, default 8501).

CLI: `.\venv\Scripts\python.exe run_monitor.py alerts | report | collect | backfill | test-aws | test-email | set-mode live|demo`
(`--profile NAME` overrides `aws.profile`; `--skip-fetch` analyses stored data without calling AWS). An invalid config
exits with code 2 and a message saying which key to fix.

**Retries:** exactly one retry layer – the app's exponential back-off on throttling. botocore retries are disabled
(`total_max_attempts=1`; note that botocore's legacy `max_attempts=1` would still allow one hidden retry).

---

## 8. Security notes
* Use the read-only policy above; rotate the access key every 90 days.
* Keys live in `%USERPROFILE%\.aws\credentials` (AWS CLI standard), never in this project; the app never prints them.
* `config.json` may contain an SMTP password if you typed one – keep the folder private (it is in `.gitignore`).
* Both dashboards listen on `127.0.0.1` only and have no login. Use an authenticated reverse proxy to share them.
* The web API is read-only. Only `POST /api/fetch` calls AWS. It runs one fetch at a time, needs the header
  `X-Costgov-Request: 1` (a cross-site request guard) and is refused in demo mode. Requests with a Host other than
  `localhost` / `127.0.0.1` are rejected.
* No API response contains AWS keys or the SMTP password. `/api/settings` reports only whether a password is set.
* All AWS calls are read-only; the app never writes to AWS.

## 9. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `FAIL sts:GetCallerIdentity` / “InvalidClientTokenId / ExpiredToken” | Wrong/rotated key or missing profile. Re-run `aws configure --profile costgov`. |
| `FAIL … AccessDenied – add IAM action 'x:Y'` | Add that action to the user's policy (see `iam_policy.json`). |
| `FAIL organizations:DescribeOrganization … NOT from the management account` | Credentials belong to a member account; Cost Explorer there sees only that account. Create the user in the management account. |
| `FAIL ce:GetCostAndUsageWithResources … NOT enabled` | Enable *Resource-level data at daily granularity* (§4.2); wait up to 48 h. Everything else still works. |
| Warning “No resource-level data for: …” (`no_resource_data`) | Those services are not enabled for resource-level data (or report no resource IDs). The fetch **continues** with the remaining services; the list is shown on the Resource-Level page. Enable them in Cost Management preferences if needed. |
| Gaps in resource history | The app was not running on those days; AWS keeps only 14 days, so the gap is permanent (CUR 2.0 would be required, §2). |
| Governance page: tag coverage 0 % / tag missing | Tag key not activated in *Cost allocation tags*, or activated < 24 h ago, or not in `governance.tag_keys`. |
| “No Cost Categories are defined yet.” | None exist in Billing → Cost Categories (optional). |
| “No AWS cost budgets found” | AWS Budgets returned no cost budgets (or `use_aws_budgets` is false). Create budgets in AWS; only non-zero local targets are shown meanwhile. |
| “Reconciliation: stored totals differ…” | Stored rows do not add up to the AWS daily total (> $0.01 or 0.5 %). Run `collect` again; if it persists, compare with Cost Explorer using the steps on *Data health*. |
| “No data yet: run backfill” | Live mode with an empty database; see §4.5. |
| “Dashboard not built” (HTTP 503) | `web\dist` is missing; run `setup_windows.bat` (needs Node.js) or `cd web; npm ci; npm run build`. |
| “NO per-account budgets” warning | Only organisation-level budgets exist; add *Linked account* budgets. |
| “Configured metric is X but stored data is Y” banner | `aws.metric` changed but no fetch ran yet; run `collect` (it backfills automatically). |
| Numbers differ from the invoice | Cost Explorer ≠ invoice (credits/refunds, tax, metric choice: amortised vs unblended). |
| Task runs but nothing happens | Check `logs\task_output.log`; ensure `mode` is `live`; run `run_monitor.bat test-aws`. |
| “Another monitoring run is still in progress” | A lock file in `data\` younger than 30 minutes; it clears itself. |

## 10. Tests and what was verified

`pip install -r requirements-dev.txt` then `python -m pytest tests`. The suite runs entirely against **fake** Cost
Explorer / Budgets / Organizations / STS clients and covers: each cost metric and metric validation, currency from
`Unit`, tag grouping incl. untagged and coverage, Cost Categories (empty and non-empty), Budgets pagination / empty /
denied, environment classification order, DataUnavailable → continue, UTC dates, the single retry layer, SQLite
migration of an existing database, `test-aws` output, pagination, throttling, auth failures, change detection, anomaly
maths, Excel/e-mail generation, SMTP, alert de-duplication, every Streamlit page (AppTest), data integrity (unique
keys, re-fetch gives identical totals, reconciliation, live mode never imports demo data, BOM-tolerant config,
`set-mode`) and every web API endpoint (`tests/test_api.py`).

Web front end (from `web\`):
```powershell
npm test              # Vitest: formatting, dates, series utilities
npm run typecheck
npm run lint
npm run build
npx playwright test   # smoke test: every page in demo mode, light + dark; fails on console errors
```
The Playwright run starts its own API server on port 8599 with a throw-away demo database and saves screenshots to
`docs\screenshots\` (`overview`, `accounts`, `account-detail`, `services`, `resources`, `governance`, `alerts`,
`data-health`, `settings`, each `-light.png` and `-dark.png`). Run `npx playwright install chromium` once first.

**Not verified in the build environment:** no live backfill was run, and the `.bat`/PowerShell scripts were
not executed by the build. Use `test-aws`, `schtasks /Run`, and compare one day's totals with the Cost Explorer console.

## 11. Project layout
```
web/                      React + TS + Tailwind + shadcn/ui dashboard (src/pages, src/components, e2e/)
costgov/api.py            FastAPI read-only API + serves web/dist (127.0.0.1:8501)
app.py                    Classic Streamlit entry point (kept)
run_monitor.py            CLI for scheduled jobs, test-aws and set-mode
iam_policy.json           The only IAM policy needed (management account, read-only)
costgov/aws_client.py     Cost Explorer / Budgets / Organizations client (pagination, back-off, verify checks)
costgov/collector.py      Fetch → SQLite (14-day resource window, tags, Cost Categories, budgets, change detection)
costgov/db.py             SQLite schema, additive migrations, metric switch
costgov/classify.py       Production / Non-Production rules
costgov/analytics.py      KPIs, anomalies, budgets, governance summary, recommendations
costgov/money.py          Currency formatting from the API Unit
costgov/reports.py        12-hour report data + Excel (incl. Governance sheet)
costgov/emailer.py        HTML e-mails + SMTP
costgov/monitor.py        6h / 12h jobs and alert storage
costgov/demo.py           Synthetic demo data
costgov/views.py, ui.py   Dashboard sections and UI helpers
scripts/install_tasks.ps1 Task Scheduler registration
tests/                    Automated tests (fakes in tests/fakes.py)
```
