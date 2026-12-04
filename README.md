# DevGuard AI — AI On-Call Engineer

**An intelligent application monitoring and incident recovery platform that helps developers detect failures, investigate root causes, safely test suggested fixes, and verify application recovery.**

DevGuard AI brings important parts of the incident-response workflow into one platform. It monitors application health, detects errors, analyzes logs and stack traces, recommends fixes, tests supported fixes in a temporary sandbox copy, and tracks whether the live application has recovered.

**Safety first:** DevGuard AI never automatically modifies your original application source code. It proposes fixes, tests temporary copies, and records approval decisions. Developers remain in control of applying changes.

---

## The Problem

When an application fails, developers often need to:

- Identify when and where the failure occurred.
- Search logs and stack traces to understand the cause.
- Investigate possible solutions.
- Test code changes without affecting the running application.
- Review and approve proposed fixes.
- Confirm that the application is actually working again.

These activities can be time-consuming and difficult to track across separate tools.

## The Solution

DevGuard AI combines application monitoring, incident detection, rule-based diagnosis, optional LLM assistance, sandbox testing, human approval, and live recovery verification in one incident-management workflow.

## Key Features

### 1. Live Application Monitoring
- Monitor application health through configurable health checks.
- Track response times, availability, request counts, and error rates.
- Collect CPU, memory, latency, and database health metrics from supported applications.
- Store monitoring history and display application status.

### 2. Intelligent Incident Detection
- Detect application errors from structured JSON logs.
- Classify incidents as Critical, High, Medium, or Low.
- Suppress duplicate incidents and merge repeated errors.
- Escalate critical incidents and repeated high-severity incidents.

### 3. AI-Assisted Diagnosis
- Analyze stack traces and application errors using a rule-based diagnosis engine.
- Support optional LLM-based diagnosis when configured.
- Display the diagnosis source, supporting evidence, and confidence score.
- Distinguish rule-based results from LLM-generated results.

### 4. Suggested Code Fixes
- Display proposed code changes as highlighted diffs.
- Explain why a change is suggested.
- Keep AI-generated patches separate from executable code.
- Never automatically modify the original application source.

### 5. Sandbox Testing
- Apply supported fixes to a temporary copy of the application.
- Run tests in a separate process with configured time and resource limits.
- Display passed, failed, and skipped test results.
- Remove the temporary copy after testing.

### 6. Role-Based Approval Workflow
- Engineers can investigate incidents, run sandbox tests, and recommend fixes.
- Administrators can approve or reject proposed fixes with a reason.
- Record reviewer information, roles, timestamps, and decisions.
- Enforce permissions through backend authorization checks.

### 7. Recovery Verification
- Track sandbox test success separately from live application recovery.
- Perform read-only health checks against the actual running application.
- Verify whether the application has recovered after a developer applies the fix.
- Maintain recovery verification history.

### 8. Analytics and Reports
- Track Mean Time to Recovery (MTTR).
- View availability, incident trends, and frequently occurring errors.
- Generate incident postmortems.
- Export reports in CSV and JSON formats.

### 9. Additional Capabilities
- Incident assignment and investigation notes.
- Email, Slack, Microsoft Teams, and webhook notification integrations.
- Retry handling and duplicate notification suppression.
- Audit logging and runtime configuration.
- Multiple monitored applications.
- User management and role-based access control.
- Database backup and restore.
- Docker support and GitHub Actions workflow.

---

## How It Works

```mermaid
flowchart TD
    A[Monitored Application] --> B[Health Checks and Log Monitoring]
    B --> C{Incident Detected?}
    C -->|No| B
    C -->|Yes| D[Incident Creation]
    D --> E[AI-Assisted Diagnosis]
    E --> F[Suggested Code Fix]
    F --> G[Sandbox Testing]
    G --> H{Sandbox Tests Passed?}
    H -->|No| I[Review Failure]
    H -->|Yes| J[Engineer Recommends Fix]
    J --> K[Admin Approval]
    K --> L[Developer Applies Fix]
    L --> M[Live Recovery Verification]
    M --> N[Analytics and Audit History]
```

## User Roles

| Capability | Viewer | Engineer | Admin |
|---|:---:|:---:|:---:|
| View dashboards, incidents, and reports | Yes | Yes | Yes |
| Comment, assign, and investigate incidents | | Yes | Yes |
| Run diagnosis and sandbox tests | | Yes | Yes |
| Recommend fixes | | Yes | Yes |
| Start and stop monitoring | | Yes | Yes |
| Approve or reject fixes | | | Yes |
| Manage settings, users, and applications | | | Yes |

Permissions are enforced by backend authorization checks, not only by hiding interface elements.

## Technology Stack

| Area | Technologies |
|---|---|
| Backend | Python, Flask |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite |
| Diagnosis | Python rule-based engine, optional LLM integration |
| Authentication | Session-based authentication, Authlib, Google OAuth |
| Testing | Pytest, JavaScript UI tests |
| Deployment | Waitress, Docker, Docker Compose |
| CI/CD | GitHub Actions |

## Project Structure

```text
DevGuard-AI/
│
├── analyzer/          # Error analysis and diagnosis
├── api/               # Application API routes
├── auth/              # Authentication and authorization
├── database/          # Database operations and migrations
├── docs/              # Technical documentation
├── incidents/         # Incident management
├── monitoring/        # Health checks and monitoring
├── notifications/     # Notification integrations
├── repair/            # Suggested fixes and repair workflow
├── sample_app/        # Demo application with intentional bugs
├── scripts/           # Utility and maintenance scripts
├── static/             # CSS and JavaScript assets
├── templates/          # HTML templates
├── tests/              # Automated tests
├── verification/       # Recovery verification
│
├── app.py              # Flask application entry point
├── serve.py            # Production server entry point
├── create_admin.py     # Initial administrator setup
├── requirements.txt    # Python dependencies
├── Dockerfile
├── docker-compose.yml
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.11 or later
- pip
- Git

### 1. Clone the repository

```bash
git clone https://github.com/padmapriyadev123/DevGuard-AI.git
cd DevGuard-AI
```

### 2. Create a virtual environment

**Windows PowerShell:**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**Linux/macOS:**

```bash
python -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install -r requirements.txt
```

### 4. Configure environment variables

**Windows PowerShell:**

```powershell
Copy-Item .env.example .env
```

**Linux/macOS:**

```bash
cp .env.example .env
```

Configure the required application settings in `.env`. Keep secret values private and never commit this file.

### 5. Create the first administrator

```bash
python create_admin.py
```

Follow the prompts to create the administrator account.

### 6. Start the sample application

Open a separate terminal, activate the virtual environment, and run:

```bash
python sample_app/app.py
```

The sample application runs on port `5001` and contains intentional bugs for demonstrating incident detection and recovery.

### 7. Start DevGuard AI

In another terminal, activate the virtual environment and run:

```bash
python app.py
```

For production-style local serving, use:

```bash
python serve.py
```

### 8. Open the dashboard

Visit:

**http://127.0.0.1:5000**

Sign in using the administrator account you created.

Start monitoring and use the failure simulation on the Overview page to explore the incident-response workflow.

## Authentication

### Google Sign-In

DevGuard AI supports Google sign-in using OAuth 2.0 and OpenID Connect through Authlib.

- Existing accounts can be linked using the same verified email address without changing their assigned role.
- New Google users receive the Viewer role by default.

See [Google OAuth Setup](docs/GOOGLE_OAUTH_SETUP.md).

### Email Verification

Self-registration supports email verification using a six-digit OTP.

- OTP validity: 5 minutes.
- Maximum verification attempts: 5.
- Resend cooldown: 60 seconds.
- Admin-created and existing accounts remain available without requiring re-verification.

SMTP configuration is required for email delivery. Without SMTP, public registration is closed, but administrators can still create accounts.

See [Email Verification Setup](docs/EMAIL_VERIFICATION.md).

## Running Tests

Run the Python test suite:

```bash
python -m pytest -q
```

The repository also contains UI tests:

```bash
cd tests/ui
npm install
bash run.sh smoke_pages.js
bash run.sh flow.js
node verify_page.js
```

The UI tests require Node.js 18 or later.

Test results can vary depending on the operating system, Python version, dependencies, and environment configuration. Refer to the project documentation for test evidence and known platform-specific limitations.

## Docker Deployment

Build and start the application using Docker Compose:

```bash
docker compose up --build
```

For deployment configuration, see [Deployment Documentation](docs/DEPLOYMENT.md).

## Security and Reliability

DevGuard AI includes several security and reliability mechanisms:

- Password hashing using PBKDF2.
- Server-side, revocable sessions.
- CSRF protection for state-changing requests.
- Login lockout and per-user API rate limiting.
- Role-based backend authorization.
- Security headers and Content Security Policy.
- Redaction of secrets in stack traces and LLM prompts.
- Audit logging for state-changing operations.
- Retry handling and duplicate suppression for notifications.
- Temporary-copy testing instead of modifying original source files.

## Limitations and Design Decisions

DevGuard AI is designed with explicit safety boundaries:

- **Sandbox limitations:** The sandbox uses a separate process, temporary directory, timeout, and resource limits where supported. It is not a complete security boundary against hostile code.
- **Supported fixes:** Automatic sandbox testing is limited to the built-in fix catalogue and its supported sample application bug types.
- **Manual application:** Developers must review and apply approved fixes to the original source code.
- **Diagnosis confidence:** Rule-based confidence is heuristic, not a statistical probability. LLM-generated confidence should also be reviewed.
- **Availability:** Availability measurements depend on the configured health-check interval.
- **Deployment architecture:** The current implementation uses SQLite and a single-process design. Some limits, including API rate limiting, are process-specific.
- **Integrations:** External services such as SMTP, Slack, Teams, and LLM providers require configuration and separate integration testing.

## Documentation

- [API Documentation](docs/API.md)
- [Google OAuth Setup](docs/GOOGLE_OAUTH_SETUP.md)
- [Email Verification Setup](docs/EMAIL_VERIFICATION.md)
- [Deployment Guide](docs/DEPLOYMENT.md)
- [Authentication Upgrade Report](docs/AUTHENTICATION_UPGRADE_REPORT.md)
- [Upgrade Report](docs/UPGRADE_REPORT.md)

## Project Links

- **GitHub Repository:** https://github.com/padmapriyadev123/DevGuard-AI
- **Demo Video:** Add your YouTube demonstration video link here.
- **Hackathon:** Homingo HackDays — Edition 01
- **Track:** Automation
- **Project:** B3 — The AI On-Call Engineer

---

## Why DevGuard AI?

DevGuard AI demonstrates how application monitoring, incident diagnosis, safe code-change testing, human approval, and recovery verification can work together in a single developer-focused platform.

**Detect the failure. Understand the cause. Test the fix. Verify the recovery.**
