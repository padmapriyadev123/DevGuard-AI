# Authentication upgrade report: Google sign-in on top of Gmail OTP

Base: `DevGuard-AI-With-Gmail-OTP.zip`. The project was extended in place; nothing was rewritten and no existing feature was removed.

## What was added
| File | Change |
|---|---|
| `auth/google.py` (new) | Authlib OpenID Connect client (scope `openid email profile`), cached per settings. |
| `auth/service.py` | `google_sign_in()` (account-linking rules), `GoogleRejected`, `google_linked()`. |
| `auth/routes.py` | `GET /auth/google/login`, `GET /auth/google/callback`, fixed-text error messages, `safe_next()` now also refuses `/auth/…`. |
| `auth/__init__.py` | `google_enabled` made available to templates. |
| `database/db.py` | Migration **v7** (`user_identities`) and `backup_before_migration()`. |
| `config.py` | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` readers. |
| `templates/login.html`, `register.html`, `static/auth.css` | *Continue with Google* / *Sign up with Google* buttons, same design, responsive. |
| `requirements.txt`, `.env.example`, `.gitignore` | `authlib`, Google variables, `backups/` ignored. |
| `tests/test_google_auth.py`, `tests/test_google_migration.py`, `tests/fake_google.py` (new) | 80 new tests. |
| `tests/test_migration_and_cli.py`, `tests/test_email_otp.py` | Two assertions that hard-coded "migrations 1..6" now include v7 (no behaviour change). |
| `docs/` | `GOOGLE_OAUTH_SETUP.md`, this report, `EMAIL_VERIFICATION.md` (updated). |

Unchanged: RBAC (`auth/permissions.py`, decorators), password login, OTP code (`auth/otp.py`), every dashboard / incident / monitoring module, logout.

## Security design (each point has tests)
* **state + nonce + code exchange + ID-token validation** by Authlib; the client secret is used only server-side and appears in no page, script or URL (tested by scanning pages, templates and static files).
* **Email**: `email` must be valid and `email_verified` true (bool or the string `"true"`); everything else is refused.
* **No role changes**: linking never writes `role`; new Google users are `viewer`; claims such as `role`/`hd` are ignored. Tested for all three existing roles.
* **No duplicates**: one account per email (case-insensitive); a Google identity maps to one user and a user has one Google identity (enforced in code *and* by DB unique constraints).
* **Pre-hijack protection**: Google ownership of an unverified pending registration replaces its password with an unusable one.
* **Session**: session cleared and CSRF token regenerated on login (fixation), HttpOnly + SameSite=Lax cookie, Secure in production, server-side session invalidated on logout (a copied cookie is dead).
* **Open redirect**: `next` must be a local path; `//host`, `https://…`, backslashes and `/auth/…` fall back to `/`.
* **Rate limiting**: 30 Google starts and 30 callbacks per IP per 15 min, persisted in SQLite like the existing limits.
* **Safe errors**: only fixed texts are shown; Google/URL text is never echoed; logs contain exception class names only.
* **No account enumeration** added: Google outcomes reveal nothing about other addresses; password-login and registration responses are untouched.

## Database safety
Migration v7 only **creates** `user_identities` (FK to `users`, `ON DELETE CASCADE`, unique `(provider, subject)` and `(user_id, provider)`). `users` gets **no new column**; passwords, roles, incidents, approvals, audit and sessions are not touched.
Before any pending migration runs on an existing database that holds data, a **verified online backup** (SQLite backup API + `PRAGMA integrity_check`) is written to `backups/pre-migration-v7-<timestamp>.db` (or `<db folder>/backups/` for a custom `DEVGUARD_DB`); if the backup fails, the migration does not run. Re-running is a no-op and makes no second backup. Tested on a simulated v6 database holding your three accounts, an incident, a diagnosis, an approval, an audit row, a comment and a session: all rows are byte-identical after the upgrade.

## Test results
`python -m pytest -q` → **475 passed** (395 existing + 80 new). Requirement coverage:
* Google: success, cancelled authorization, invalid / missing / foreign / replayed state, wrong nonce, wrong audience, wrong issuer, expired token, forged signature, unverified / missing / malformed email, existing-account linking (3 roles), duplicate prevention, role preservation, inactive accounts, token-endpoint failure, unreachable Google, not configured, rate limits, session fixation, logout.
* OTP (existing 77 tests, unchanged and passing): correct, incorrect, expired, 60 s cooldown, 5-attempt lock, reuse, SMTP failure, no plaintext / log exposure.
* RBAC: Admin / Engineer / Viewer matrix over HTTP (existing) plus the same permissions asserted for sessions created through Google.
* Mutation check: deliberately breaking the email-verified check, the Viewer default, role preservation, session reset and pending-password replacement each made tests fail.

## Validation against your checklist: what was and was not verified
| # | Item | Status |
|---|---|---|
| 1 | Google sign-in works | **Verified against a local OpenID provider** that signs real ID tokens, with the real Authlib code, including over HTTP against the running server and in a browser-rendered page. **Not verified against Google itself**: that needs your Client ID/secret and a registered redirect URI; I had neither. Follow `GOOGLE_OAUTH_SETUP.md` §6 for the 2-minute real check. |
| 2 | Gmail OTP delivery with real credentials | **Not verified.** No Gmail credentials were available. The SMTP path (STARTTLS, login, message) is tested against a local SMTP server. |
| 3 | Password login still works | Verified (tests + live run, all three roles, and on an upgraded v6 database). |
| 4 | Three existing accounts preserved | Verified on a **simulated** database with those three addresses. Your real `devguard.db` was not in the zip, so I never touched it; the automatic backup protects it on first start. |
| 5 | Roles unchanged | Verified (Admin/Engineer/Viewer keep the same id, role and permission set after linking). |
| 6 | Dashboard tabs | Existing tests cover every dashboard API for all roles and pass; the live run loaded `/`, metrics, incidents, analytics, monitoring, users, settings with correct 200/403 per role. No full browser click-through of every tab was done. |
| 7 | Monitoring start/stop | Existing RBAC tests (start/stop as Engineer; denied for Viewer) pass. |
| 8 | Diagnosis / recovery workflows | Existing lifecycle, recovery and sandbox tests pass. |
| 9 | All automated tests | 475 passed. |

## Limitations / notes
* Google accounts have no password and DevGuard has no password-reset, so no "forgot password" link is shown (as you specified).
* Logging out ends the DevGuard session only; it does not sign you out of Google.
* If an Admin edits a linked user's email, the Google link follows the stable Google `sub`, not the email.
* New Google users are Viewers; an Admin promotes them in **Users**. To make a colleague an Engineer *before* their first Google login, create their account as Engineer with their Gmail address.
* While the Google consent screen is in "Testing", only listed Test users can sign in.
