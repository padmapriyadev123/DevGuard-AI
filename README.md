# DevGuard AI — AI On-Call Engineer

DevGuard watches your applications, detects failures, explains likely causes using real logs and stack traces, and proposes code fixes. It **tests supported fixes safely in a sandbox copy**, lets an Admin approve or reject them, and then **verifies that the live application has recovered**.

DevGuard never automatically edits your real source code. It suggests a fix, tests a temporary copy, and records the decision. You review and apply the change yourself.

## What You Can Do

| Step | What Happens | Where |
|---|---|---|
| Monitor | Health checks with retry/backoff, response time and availability. For applications exposing `/metrics`, it can also collect request counts, 5xx errors, latency, CPU, memory and database health. | Live Monitoring |
| Detect | Errors from application JSON logs become incidents with Critical, High, Medium or Low severity. Duplicate errors are grouped, and escalation rules raise important incidents. | Incidents |
| Diagnose | Stack-trace parsing and a rule-based diagnosis engine are always available, with optional LLM assistance. Results show their source, evidence and confidence. | AI Diagnosis |
| Suggest | A highlighted code diff shows a proposed change. AI-written patches are displayed but **never executed or automatically approved**. | Suggested Fixes |
| Test | Supported patches are applied to a temporary copy and tested in a separate process with resource and time limits. Results show passed, failed and skipped tests. The temporary copy is deleted afterwards. | Sandbox Testing |
| Decide | An Engineer can recommend a fix. An Admin can approve or reject it with a reason. The reviewer, role and decision time are recorded. | Incident → Suggested Fix |
| Recover | Sandbox success and live application recovery are tracked separately. Live verification uses read-only GET requests against the actual application. | Recovery Verification |
| Learn | Review MTTR, availability, trends and common errors. Export CSV/JSON reports and generate postmortems. | Analytics |

Additional capabilities include incident assignment and investigation notes, email/Slack/Teams/webhook alerts with retry and duplicate suppression, audit logs, runtime settings, multiple monitored applications, user management, backup and restore, Docker support and CI.

## How It Works

1. Connect an application and start monitoring.
2. DevGuard detects an application failure and creates an incident.
3. Run diagnosis to inspect the likely cause and supporting evidence.
4. Review the suggested code change.
5. Run supported fixes through sandbox testing.
6. An Engineer recommends the fix and an Admin approves or rejects it.
7. Apply the approved change to your real source code yourself.
8. Restart the application and verify live recovery.

## Quick Start

### Requirements

- Python 3.12 recommended
- pip
- Git (optional)

### Windows — PowerShell

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python create_admin.py
```

Start the sample application in a **first terminal**:

```powershell
python sample_app/app.py
```

Start DevGuard in a **second terminal**:

```powershell
python app.py
```

For production-style local serving, use:

```powershell
python serve.py
```

### Linux / macOS

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python create_admin.py
```

Start the sample application in one terminal:

```bash
python sample_app/app.py
```

Start DevGuard in another terminal:

```bash
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000), sign in, and press **Start Monitoring**.

On the Overview page, use **Simulate a failure** to try the demonstration workflow. Watch the incident appear, run diagnosis and sandbox testing, review the proposed fix, and follow the approval and recovery workflow. Apply the approved change to `sample_app/app.py` yourself, restart the sample application, and select **Verify live application**.

The sample application includes three intentional bug scenarios for demonstration.

## User Roles and Permissions

Users can be created through **User Management** by an Admin.

| Permission | Viewer | Engineer | Admin |
|---|:---:|:---:|:---:|
| View dashboards, incidents and reports | Yes | Yes | Yes |
| Comment, assign, diagnose and sandbox-test | | Yes | Yes |
| Verify live recovery and recommend fixes | | Yes | Yes |
| Start or stop monitoring | | Yes | Yes |
| Approve or reject fixes | | | Yes |
| Manage settings, applications, notifications, audit logs and users | | | Yes |

Permissions are enforced by the backend, not just by hiding interface buttons. Unauthorized operations return HTTP 403.

See [docs/API.md](docs/API.md).

## Google Sign-In

DevGuard supports **Continue with Google** and **Sign up with Google** using OAuth 2.0 / OpenID Connect through Authlib.

- A Google account can be linked to an existing account with the same verified email.
- Linking does not change the existing account's role.
- New Google users receive the Viewer role.

Setup instructions: [docs/GOOGLE_OAUTH_SETUP.md](docs/GOOGLE_OAUTH_SETUP.md).

Additional details and test evidence: [docs/AUTHENTICATION_UPGRADE_REPORT.md](docs/AUTHENTICATION_UPGRADE_REPORT.md).

## Email Verification — Gmail OTP

Self-registration requires email verification using a six-digit code.

- Code validity: 5 minutes
- Maximum attempts: 5
- Resend cooldown: 60 seconds

Accounts created by an Admin and existing accounts are already verified.

SMTP is required for email delivery. For example, Gmail can be configured using an App Password. Without SMTP configuration, public registration is closed, but Admins can still create accounts.

See [docs/EMAIL_VERIFICATION.md](docs/EMAIL_VERIFICATION.md) for configuration, local testing and security details.

## Configuration

Environment-specific values and secrets are configured through environment variables. Start with `.env.example`.

Configuration includes:

- Application secret key
- Optional LLM API key and model
- SMTP settings
- Slack, Teams and webhook integrations
- Public application URL
- Operational limits

Admins can also change supported non-secret operating settings through the application's **Settings** page.

Secrets are not displayed in the UI or API and are not stored in the database.

### Optional LLM Diagnosis

Set `DEVGUARD_LLM_API_KEY` and `DEVGUARD_LLM_MODEL` to enable optional LLM-based diagnosis. The integration uses the Anthropic Messages API; `DEVGUARD_LLM_URL` can override the endpoint.

Without these settings, DevGuard uses its built-in rule-based diagnosis engine.

## Run the Tests

Run the Python test suite:

```bash
python -m pytest -q
```

The project also includes UI checks under `tests/ui`. These use Node.js and jsdom.

From the project root, with Node.js 18 or newer installed:

```bash
cd tests/ui
npm install
bash run.sh smoke_pages.js
bash run.sh flow.js
node verify_page.js
```

Test results can vary by operating system and environment. Run the commands locally to confirm the current results before reporting a test count.

## Operations

- **Production:** Run `python serve.py` using Waitress behind an HTTPS reverse proxy, with `DEVGUARD_ENV=production`.
- **Docker:** Run `docker compose up --build`.
- **Backup:** Run `python scripts/backup_db.py`.
- **Restore:** Run `python scripts/restore_db.py BACKUP.db`.
- **Logs:** Application and incident logs are stored under `logs/`.
- **CI:** GitHub Actions workflow is configured in `.github/workflows/ci.yml`.

Deployment details: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Security Notes

- Passwords are stored as PBKDF2 hashes.
- Sessions use server-side storage and revocable, HttpOnly, SameSite cookies. Secure cookies are enabled in production.
- CSRF tokens protect write operations.
- Login lockout and per-user API rate limits are implemented.
- Security headers and a Content Security Policy are configured.
- Dashboard UI updates use text nodes rather than `innerHTML`.
- Secrets in stack traces and LLM prompts are redacted.
- State-changing API operations are recorded in the audit log.

## Honest Limitations

- **The sandbox is not a security boundary.** It uses a separate process, a temporary directory, an allow-listed environment, a timeout and OS resource limits where supported. This protects against accidental damage, not hostile code. AI-written patches are never executed.
- Only the built-in fix catalogue, covering three sample-app bug types, is automatically sandbox-testable. Other errors receive diagnosis and guidance rather than an automatically tested patch.
- Rule-based confidence is a heuristic score. LLM confidence reflects the model's own assessment; neither is a probability.
- Availability is calculated from sampled health checks and depends on the configured check interval.
- SQLite is used with a single-process deployment model. API rate limiting is per process.
- Windows and Linux/macOS can behave differently, particularly for process isolation, resource limits and file permissions.
- Real Slack, Teams and SMTP provider delivery, real LLM calls, Docker image builds and real-browser visual testing should be independently verified in the target deployment environment.

For additional upgrade and implementation details, see [docs/UPGRADE_REPORT.md](docs/UPGRADE_REPORT.md).

## Project Links

- **GitHub Repository:** https://github.com/padmapriyadev123/DevGuard-AI


---

**Detect the failure. Understand the cause. Test the fix. Verify the recovery.**