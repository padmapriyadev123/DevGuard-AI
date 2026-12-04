# Email verification (Gmail OTP)

New self-registered accounts must prove they own their email address with a 6-digit code before they can sign in.
Accounts created by an Admin (User Management, `create_admin.py`) and every account that existed before this upgrade are already verified.

## How it works
1. **Register** (`/register`): name, email, password, confirm. The account is created as an unverified **Viewer** (public registration can never create any other role).
2. A random 6-digit code is emailed to that address. The page `/verify-email` asks for it.
3. **Verify**: correct code within 5 minutes → account marked verified → redirect to the login page → sign in.
4. **Resend**: allowed 60 seconds after the previous code; a new code cancels the old one.
5. **Login before verifying**: the right password sends you back to the verification page (and mails a fresh code if the 60 s cooldown allows). No session is created. A wrong password gives the same generic error as always.

## Gmail setup
1. Use a Google account for sending (a dedicated one is best). Turn on **2-Step Verification**.
2. Create an **App Password**: https://myaccount.google.com/apppasswords (16 characters, shown in groups of four; spaces are fine).
3. Put these in `.env` (copy `.env.example` first; the example file never contains secrets and your existing `.env` is never overwritten):

       DEVGUARD_SMTP_HOST=smtp.gmail.com
       DEVGUARD_SMTP_PORT=587
       DEVGUARD_SMTP_TLS=starttls
       DEVGUARD_SMTP_USER=yourname@gmail.com
       DEVGUARD_SMTP_PASSWORD=abcd efgh ijkl mnop
       DEVGUARD_SMTP_FROM=yourname@gmail.com

4. Restart DevGuard. **Settings > Environment** shows "Email verification (OTP): Available". Use **Settings > Notifications** to send a test alert if you also want incident emails (`DEVGUARD_SMTP_TO`).
Port 465 with `DEVGUARD_SMTP_TLS=ssl` also works. Gmail limits sending (about 500 messages/day for a normal account).
Problems: *535 / "Username and Password not accepted"* → not an App Password, or 2-Step Verification is off. *Mail arrives in spam* → ask the first users to mark it "not spam"; use a dedicated sender.

## Trying it locally without Gmail
    python scripts/dev_smtp_server.py                 # terminal 1: a mail catcher on 127.0.0.1:1025 that PRINTS each email
    # .env:  DEVGUARD_SMTP_HOST=127.0.0.1  DEVGUARD_SMTP_PORT=1025  DEVGUARD_SMTP_TLS=none  DEVGUARD_SMTP_FROM=devguard@localhost
    python app.py                                     # terminal 2
Open http://127.0.0.1:5000/register, register, read the code in terminal 1, enter it. (The catcher is a development tool: only it prints codes, DevGuard never does. Never expose it to a network.)
Things to try: a wrong code (4 attempts left), 5 wrong codes (locked; use Resend), waiting 5 minutes (expired), Resend twice quickly (60 s cooldown), signing in before verifying, registering the same address twice.

## Security design
| Requirement | How it is met |
|---|---|
| Secure 6-digit code | `secrets.randbelow(10**6)`, zero-padded (`000042` is possible). |
| Never store the code | Only an HMAC-SHA256 (key = the app secret, plus a per-code salt) is stored. The database, logs, audit log, API and error messages never contain it (tested by scanning all of them). Changing `DEVGUARD_SECRET_KEY` invalidates outstanding codes; users just press Resend. |
| 5-minute expiry | `expires_at`; expired codes are rejected and invalidated. |
| 60 s resend cooldown | Checked and reserved in one transaction, so simultaneous resends cannot both pass. Failed sends do not start it. |
| Max 5 wrong attempts per code | Counted atomically; the 5th wrong guess locks the code; even the right code is then refused. |
| No replay | A code is consumed with a compare-and-set inside one write transaction; two simultaneous submissions cannot both succeed (tested with 8 threads). A new code, a successful verification, or a re-registration invalidates every older code. |
| Rate limits | Sending: 5 codes/hour per address, 20/hour per IP. Guessing: 40 attempts/15 min per IP (on top of 5 per code). Registration: 10/hour per IP (existing). |
| Browser binding | The code only works in the browser that started the registration (a random token in that browser's signed cookie; only its hash is stored). Someone who registers your address first cannot use your code, and cannot make you verify their password. If you open the link on another device, simply sign in there: that sends a fresh code bound to that browser. |
| No account enumeration | Registering an address that already has an account shows the **same** page as a new registration and changes nothing; the owner receives an email saying an account exists (no code). Wrong-password logins are unchanged. *(This replaces the old "email already registered" error.)* |
| Pending accounts can't squat an address | Re-registering a pending address replaces the pending details (the real mailbox owner wins). Unverified self-registrations are deleted after 24 h. |
| Unverified cannot log in | Checked after the password, before any session or `last_login`. |
| Duplicate emails | Unique, case-insensitive, whitespace-trimmed. |
| Roles | Verification grants nothing: roles and the permission matrix are unchanged (pinned by a test against the original permission sets). |
| SMTP safety | Credentials only from environment variables, never logged. For OTP mail an unknown TLS mode is refused, and unencrypted SMTP to a remote host is refused in production. Gmail App Password spaces are stripped. Recipient and header injection are blocked. |
| Failure handling | If mail cannot be sent, no usable code is left behind and the user can retry immediately. If SMTP is not configured, registration is closed (503) and no account is created. |

## Database (migration v6, additive)
`users.email_verified` (default 0 = fail closed) and `users.email_verified_at`; new table `email_otps(user_id, otp_hash, binding_hash, created_at, expires_at, sent_at, attempts, used_at, invalidated_at)` with `ON DELETE CASCADE`.
The migration then marks **every existing account verified**, in the same transaction as the column change and the "applied" record, so an interruption is rolled back and a retry is safe. Existing users (including Admins), sessions, incidents and audit logs are untouched.

## Endpoints
`GET /verify-email`, `POST /verify-email` (field `code`), `POST /verify-email/resend`. All forms carry the CSRF token; the pages are served with `Cache-Control: no-store`. `/api/users` now includes `email_verified`; `/api/settings` reports `email_verification.available`.

## Known limitations
* Codes are mailed, so security depends on the mailbox. Gmail delivery is not instant; the cooldown and expiry are fixed (60 s / 5 min) by design.
* The pending state lives in the browser's cookie: clearing cookies mid-way means signing in again to get a new code.
* No password reset or "change email" flow exists (neither did before). If a user can no longer receive mail, an Admin can delete and recreate the account.
* Rate limits are stored per IP; users behind one shared IP share the guess budget.

## Relationship to Google sign-in (added with migration v7)
* Gmail OTP is used for **email + password self-registration**. It is unchanged by the Google upgrade.
* **Sign up with Google** skips the code because Google has already verified the address (`email_verified` is required). Those accounts are created as **Viewer**.
* If someone registered an address by password but never entered the code, and the real owner later signs in with Google, the account is verified, the pending password is **replaced by an unusable one**, and any outstanding OTPs are invalidated.
* Requirement-to-test map (all in `tests/test_email_otp.py`): correct code `test_correct_code_verifies_the_account_once`; wrong code `test_wrong_code_is_rejected_counted…`; expiry `test_expired_code_is_rejected_and_invalidated`; 60 s cooldown `test_resend_cooldown_is_60_seconds…`; 5 attempts `test_five_wrong_attempts_lock_the_code…`; reuse `test_used_code_cannot_be_replayed`; SMTP failure `test_failed_send_leaves_no_usable_code_and_no_cooldown`; no plaintext/logging `test_no_response_log_or_audit_entry_contains_the_code_or_smtp_secrets`; real SMTP protocol `test_otp_email_travels_over_a_real_smtp_connection_to_the_registrant` (local SMTP server). Delivery through real Gmail depends on your App Password and was **not** exercised from the build environment.
