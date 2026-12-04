# Google sign-in setup

DevGuard AI supports **Continue with Google** next to the normal email + password login. It uses OAuth 2.0 / OpenID Connect (authorization-code flow) through [Authlib](https://docs.authlib.org/). Password login and Gmail OTP registration are unchanged.

## 1. Create the OAuth client in Google Cloud Console
1. Open <https://console.cloud.google.com/> and create (or pick) a project.
2. **APIs & Services → OAuth consent screen**: choose *External*, fill in the app name (`DevGuard AI`), support email and developer email. Scopes needed: `openid`, `email`, `profile` (the default ones). While the app is in *Testing*, add every person who will try it (for this project: the three team addresses) under **Test users**; otherwise Google refuses them.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID** → application type **Web application**.
4. Under **Authorized redirect URIs** add exactly:
   ```
   http://127.0.0.1:8000/auth/google/callback
   ```
   The URI must match **character for character** (scheme, host, port, path). `127.0.0.1` and `localhost` are different hosts to Google *and* to your browser's cookies: pick one (this guide uses `127.0.0.1`) and open DevGuard through that same address. For a deployed site add its HTTPS URI too, e.g. `https://devguard.example.com/auth/google/callback`.
5. Copy the **Client ID** and **Client secret**.

## 2. Configure DevGuard
Put these in `.env` (never in code, never in Git: `.env` is git-ignored):
```
GOOGLE_CLIENT_ID=<client id>
GOOGLE_CLIENT_SECRET=<client secret>
GOOGLE_REDIRECT_URI=http://127.0.0.1:8000/auth/google/callback
```
`pip install -r requirements.txt` (adds `authlib`), then start the app (`python serve.py`) and open <http://127.0.0.1:8000/login>. If the two values are missing the button stays visible but explains that Google sign-in is not set up.

## 3. Gmail App Password (for OTP emails, unchanged)
Needed only for **password** self-registration (Google sign-up needs no code: Google already verified the address).
1. Turn on 2-Step Verification for the Gmail account.
2. Create an App Password at <https://myaccount.google.com/apppasswords> (16 characters; spaces are fine).
3. In `.env`:
   ```
   DEVGUARD_SMTP_HOST=smtp.gmail.com
   DEVGUARD_SMTP_PORT=587
   DEVGUARD_SMTP_TLS=starttls
   DEVGUARD_SMTP_USER=you@gmail.com
   DEVGUARD_SMTP_PASSWORD=<app password>
   DEVGUARD_SMTP_FROM=you@gmail.com
   ```
Your normal Gmail password does not work. See `EMAIL_VERIFICATION.md`.

## 4. How the flow works
1. `GET /auth/google/login` stores a safe "where to go afterwards" path and redirects to Google's consent screen. Authlib adds a random `state` (bound to this browser's signed session cookie) and a `nonce`.
2. Google redirects back to `/auth/google/callback?code=…&state=…`.
3. Authlib checks `state`, exchanges the code **on the server** using the client secret, downloads Google's signing keys and validates the ID token's signature, issuer, audience (your client id), expiry and nonce.
4. DevGuard then requires a present `email` and `email_verified = true`, and applies the account rules below.
5. A brand-new session cookie is issued (the old one is discarded, so session fixation is impossible) and you land on the dashboard.

Cancelling on Google's screen, a wrong or expired `state`, a bad token, or an unreachable Google all return you to the login page with a fixed, safe message. Nothing from the URL or from Google is ever echoed.

## 5. Account rules
| Situation | Result |
|---|---|
| Google identity (`sub`) already linked | Signs in to **that** account. |
| Verified Google email matches an existing account | The Google identity is **linked** to it. Its role, name, password and data are not touched. |
| Existing account already linked to a *different* Google identity | Refused (a recycled address must not inherit the account). |
| Existing account is deactivated | Refused; nothing is linked. |
| Existing account is an unverified self-registration | Google proves ownership, so it is verified **and its password is replaced by an unusable one** (whoever started that registration cannot keep a password). |
| No account for that email | A new **Viewer** is created. Google can never create or promote an Admin or Engineer. |
| `email_verified` false / missing | Refused. |

Admins and Engineers are therefore only ever made by an Admin (Users page) or `create_admin.py`. To let a colleague sign in with Google as Engineer: create their account as Engineer using their Gmail address; their first Google login links to it.

Accounts created through Google have no usable password; they sign in with Google. (DevGuard has no password-reset feature, so there is no "forgot password" link.)

## 6. Testing locally
* Automated: `python -m pytest tests/test_google_auth.py tests/test_google_migration.py`. These run the **real Authlib flow** against a small local OpenID provider (`tests/fake_google.py`) that signs real ID tokens. No Google credentials or network needed.
* Manual with real Google: set the three variables, open `http://127.0.0.1:8000/login`, click **Continue with Google**, choose a test user. Check **Users** (as Admin) afterwards: roles are unchanged.

## 7. Troubleshooting
| Symptom | Cause |
|---|---|
| Google shows `redirect_uri_mismatch` | The URI in Cloud Console differs from `GOOGLE_REDIRECT_URI` (check `127.0.0.1` vs `localhost`, port, trailing slash). |
| Google shows `access_denied` / "app not verified" | Add the person as a Test user, or publish the consent screen. |
| Back on login with "could not be completed" | State mismatch (cookies blocked, or you started on `localhost` and returned to `127.0.0.1`), wrong client secret, or Google unreachable. See the server log line `Google callback rejected (<ErrorClass>)`. |
| Behind HTTPS | Set `DEVGUARD_ENV=production`, `DEVGUARD_SECRET_KEY`, keep secure cookies on, and register the HTTPS redirect URI. |
