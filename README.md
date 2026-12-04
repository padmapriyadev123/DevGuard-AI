# DevGuard AI - AI On-Call Engineer

DevGuard watches your applications, detects failures, explains the likely cause from real logs and stack traces, proposes a code fix,
**tests it safely in a sandbox copy**, lets an Admin approve or reject it, and then **verifies that the live application really recovered**.
It never edits your real source code: it suggests, tests a copy, and records decisions. You apply the change.

## What you can do

| Step | What happens | Where |
|---|---|---|
| Monitor | Health checks with retry/backoff, response time, availability, plus request count, 5xx error rate, latency, CPU, memory and DB health for apps that expose `/metrics`. History is stored. | Live Monitoring |
| Detect | Errors in the app's JSON log become incidents (Critical/High/Medium/Low). Repeats are merged (duplicate suppression). Critical incidents are escalated; repeated High ones are raised to Critical. | Incidents |
| Diagnose | Stack-trace parsing + rule engine (always available) and an optional LLM. Every result says where it came from, shows its evidence, and its confidence. | AI Diagnosis |
| Suggest | Side-by-side highlighted diff of a proposed code change. AI-written patches are shown but **never executed** and cannot be approved. | Suggested Fixes |
| Test | Patch is applied to a temporary copy, tested in an isolated process (time, memory, CPU limits), per-test passed/failed/skipped report, copy deleted. | Sandbox Testing |
| Decide | Engineer recommends; Admin approves or rejects (reason required). Reviewer, role and time are stored. | Incident > Suggested fix |
| Recover | "Sandbox passed" and "live application healthy" are tracked **separately**. The live check sends read-only GET requests to the real app. | Recovery Verification |
| Learn | MTTR (sandbox vs live-verified), availability, trends, top errors, CSV/JSON downloads, generated postmortems. | Analytics |

Also: assignment and investigation notes, email/Slack/Teams/webhook alerts (retry + duplicate suppression), audit log, runtime settings,
multiple monitored applications, user management, backup/restore, Docker, CI.

## Quick start (local)

    python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env                                   # Windows: copy .env.example .env
    python create_admin.py                                 # create the first administrator (required once, before the first login)
    python sample_app/app.py                               # terminal 1: demo app on :5001 (has 3 real bugs)
    python app.py                                          # terminal 2: DevGuard on :5000  (production: python serve.py)

Open http://127.0.0.1:5000, sign in, press **Start monitoring**, then on **Overview** use *Simulate a failure*. Watch the incident appear, run the diagnosis,
run the sandbox tests, verify, approve (as Admin), apply the diff to `sample_app/app.py` yourself, restart the sample app, and click **Verify live application**.

Roles: create users in **User Management** (Admin).

| | Viewer | Engineer | Admin |
|---|:-:|:-:|:-:|
| View dashboards, incidents, reports | yes | yes | yes |
| Comment, assign, diagnose, sandbox test, verify live, recommend a fix | | yes | yes |
| Start/stop monitoring | | yes | yes |
| **Approve / reject fixes** | | | yes |
| Settings, applications, notifications, audit log, users | | | yes |

All of this is enforced by the backend (HTTP 403), not just by hiding buttons. See [docs/API.md](docs/API.md).

## Google sign-in
**Continue with Google** / **Sign up with Google** (OAuth 2.0 / OpenID Connect via Authlib) sit beside the password login. A Google login links to the existing account with the same verified email and never changes its role; brand-new Google users are Viewers. Setup: [docs/GOOGLE_OAUTH_SETUP.md](docs/GOOGLE_OAUTH_SETUP.md). Details and test evidence: [docs/AUTHENTICATION_UPGRADE_REPORT.md](docs/AUTHENTICATION_UPGRADE_REPORT.md).

## Email verification (Gmail OTP)

Self-registration now requires verifying the email address with a 6-digit code (valid 5 minutes, 5 attempts, resend after 60 s). Accounts created by an Admin and all existing accounts are already verified, so nobody is locked out.
Needs SMTP (e.g. Gmail with an App Password): see [docs/EMAIL_VERIFICATION.md](docs/EMAIL_VERIFICATION.md) for setup, local testing without Gmail (`python scripts/dev_smtp_server.py`), and the security design. Without SMTP, public registration is closed; Admins can still create accounts.

## Configuration

Everything secret or environment-specific is an environment variable (see `.env.example`): secret key, optional LLM key/model, SMTP / Slack / Teams / webhook,
public URL, limits. Non-secret operating values (interval, escalation, dedupe window, auto-assign, auto-recover, retention) can also be changed by an Admin in **Settings**.
Secrets are never shown in the UI or API and never stored in the database.

LLM: set `DEVGUARD_LLM_API_KEY` and `DEVGUARD_LLM_MODEL` (Anthropic Messages API; `DEVGUARD_LLM_URL` to override). Without them, diagnosis is rule-based and says so.

## Run the tests

    python -m pytest -q                                    # 475 tests: backend, API, RBAC matrix, notifications, OTP email verification, sandbox, migrations
    cd tests/ui && npm install && bash run.sh smoke_pages.js && bash run.sh flow.js && node verify_page.js   # dashboard + verification page UI in jsdom (needs Node 18+)

## Operations

* Production: `python serve.py` (waitress) behind an HTTPS reverse proxy, `DEVGUARD_ENV=production`. Docker: `docker compose up --build`. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
* Backup: `python scripts/backup_db.py` (online-safe, integrity-checked, rotated). Restore: `python scripts/restore_db.py BACKUP.db`.
* Logs: `logs/devguard_app.log` (structured JSON with request ids), `logs/devguard.log` (incident audit trail), and the in-app Audit log.
* CI: `.github/workflows/ci.yml` (tests, UI tests, Docker build).

## Security notes

Passwords: PBKDF2 hashes. Sessions: server-side, revocable, HttpOnly + SameSite cookies (Secure in production). CSRF tokens on every write. Login lockout and per-user API rate limits.
Security headers and a strict CSP (the dashboard builds all UI with text nodes; no `innerHTML`). Secrets in stack traces and LLM prompts are redacted. Every state-changing API call is audit-logged.

## Honest limitations

* **The sandbox is not a security boundary.** It runs a patch in a separate process with a temporary directory, an allow-listed environment, a timeout and OS memory/CPU limits (Linux/macOS). That is protection against mistakes, not against hostile code. That is why AI-written patches are never run.
* Only the built-in fix catalogue (3 bug types in the sample app) is automatically sandbox-testable. Other errors get diagnosis and guidance, not an auto-tested patch.
* Rule confidence is a heuristic score and LLM confidence is the model's own opinion; neither is a probability.
* Availability is based on sampled health checks, so it is only as precise as the check interval.
* SQLite, single process. The API rate limiter is per process.
* Tested by me on Linux with Python 3.12. You also ran the suite on Windows with Python 3.14: 301/303 passed, and the 2 failures (a Windows-only `create_admin` hang that predates the upgrade, and a POSIX-only file-mode check in my backup test) are fixed in this version but not re-run on Windows by me. On Windows, backup files are not made owner-only (no POSIX modes): keep the backups folder protected. Docker image build, real Slack/Teams/SMTP providers, a real LLM and real-browser visuals were **not** tested here. See [docs/UPGRADE_REPORT.md](docs/UPGRADE_REPORT.md).
