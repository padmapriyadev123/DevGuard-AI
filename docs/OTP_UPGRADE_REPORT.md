# Gmail OTP email verification: change report

Base: the `DevGuard-AI-Upgraded.zip` you uploaded (an untouched copy is provided as `DevGuard-AI-before-OTP-backup.zip`). It was the earlier build and lacked the two Windows fixes from the previous round, so those fixes (`create_admin.py` piped-input handling, the POSIX-only backup file-mode check, their regression test and notes) were carried forward into this build. Baseline with them: **304 tests passing**.
Result: **395 pytest tests passing** (repeated full runs) + jsdom UI suites: dashboard pages 24/24, dashboard workflow 34/34, verification page 7/7.

## Every changed file and why
| File | Change | Why |
|---|---|---|
| `database/db.py` | Migration v6; the migration runner can now run a post-step and does column change + post-step + "applied" record in ONE transaction. | Add `users.email_verified(_at)` and `email_otps`; back-fill every existing user as verified; make an interrupted migration roll back. |
| `auth/service.py` | `register()` creates an UNVERIFIED viewer and returns a mode (new / pending / exists); `authenticate()` refuses unverified accounts after the password check; `create_user` / `reset_account` mark accounts verified; stale-pending purge; `email_verified` in `public()`. | Core registration and login rules. Public registration still cannot create any role but Viewer. |
| `auth/otp.py` (new) | Code generation, HMAC storage, issue/verify/status, rate limits, cooldown, attempts, replay protection, browser binding, mail texts. | The OTP engine (Flask-free, unit-tested). |
| `auth/routes.py` | `/register` flow, `/verify-email`, `/verify-email/resend`, unverified-login handling, no-store header. | Web flow. |
| `auth/__init__.py` | CSRF now also covers the verification forms; CSRF failure returns to the page. | Same protection as login/register. |
| `notifications/__init__.py` | SMTP transport extracted (`_smtp_deliver`), `send_direct_email()` for arbitrary single recipients, Gmail App Password space handling, strict TLS rules for OTP mail. Incident-alert email path unchanged. | OTP mail must go to the registrant, not the alert list. |
| `templates/verify_email.html`, `static/verify.js`, `static/auth.css` (new / appended) | Verification page: 6-digit input, expiry + resend countdowns, resend button, messages, mobile layout. | UI. JS is an external file because the CSP forbids inline scripts. |
| `templates/auth_base.html`, `templates/register.html` | Scripts block; one sentence about the emailed code. | Support the new page. |
| `app.py` | `/api/settings` reports `email_verification.available`. | Admin visibility, no secrets. |
| `static/js/views_admin.js` | "Unverified" badge in User Management; OTP status row in Settings. | Admin visibility. |
| `scripts/dev_smtp_server.py` (new) | Local mail catcher (127.0.0.1 only) that prints emails. | Try the flow without Gmail. |
| `.env.example`, `README.md`, `docs/EMAIL_VERIFICATION.md`, `.github/workflows/ci.yml` | Gmail variables and instructions, docs, CI runs the new UI test. | Setup and operations. `.env` is never touched. |
| tests (see below) | New suite + adapted existing tests. | |

## Existing tests that changed (none deleted) and why
* `tests/test_auth.py`: all tests there now run with SMTP configured/captured (registration needs it). `test_registration_creates_a_viewer_and_login_works` follows the new flow (register, blocked login, verify, sign in). **`test_duplicate_email_is_409_case_insensitive` was replaced** by `test_duplicate_email_is_case_insensitive_and_the_response_does_not_reveal_it`: the old "409 already registered" answer reveals which addresses have accounts, which your spec forbids. This is the one deliberate behaviour change to existing registration.
* `tests/test_migration_and_cli.py`: schema versions `[1..6]` and the two new users columns. `tests/test_ops.py`: migration count compares with `len(db.MIGRATIONS)`. `tests/test_user_management.py`: user JSON gains `email_verified`. `tests/conftest.py`: a `mailbox` fixture was added (nothing existing removed).

## New tests (`tests/test_email_otp.py`, 91 tests)
Transport (STARTTLS-before-login, Gmail password spaces, recipient/header injection, insecure-SMTP refusal, alert email unaffected); code generation (6 digits, leading zeros, `secrets`); storage (no plaintext in any table, log, audit log or API); correct / wrong / malformed / expired / locked / replayed codes; browser binding; cooldown; hourly and IP limits; failed sends and one retry; **concurrency** (8 threads racing one code: exactly one success; 12 threads guessing: never more than 5 attempts); full HTTP flow; unverified login; deactivated accounts; CSRF; no-store; anti-enumeration (identical pages, owner notified); both hijack scenarios; SMTP not configured / failing; purge of stale pending accounts; the three roles pinned to the ORIGINAL permission sets plus HTTP checks per role; admin-created accounts, `create_admin.py`, admin reset; **migration from a real v1-v5 database** (admin, users, session, incident, audit rows preserved; re-run safe; interrupted run rolled back); real SMTP over a socket end to end.

## Bugs found and fixed while testing
`\d` accepted full-width digits as a "6-digit" code (now ASCII only); the 429 branch of the verification page crashed with HTTP 500 after I added a header (found by a test, fixed); two of my own tests leaked the monitor thread and made an old test flaky (fixed, 6 clean full runs).

## Not verified (be aware)
* **Real Gmail delivery was not tested** (no Gmail account here). The transport is tested against a real local SMTP server, and STARTTLS/login order against a recording stand-in, but not against smtp.gmail.com. First live test: register with your own address.
* Real browsers, Windows (you ran the previous release there), Docker and GitHub Actions were not run for this change.
* The verification page's look on a phone was not seen (jsdom tests behaviour only).
