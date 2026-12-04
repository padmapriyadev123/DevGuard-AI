"""LEGACY (targets the previous dashboard markup; its selectors no longer match the redesigned UI, so it will fail until updated).
The maintained UI tests are in tests/ui (jsdom). Kept for reference because it shows how to drive DevGuard with a real browser.
OPTIONAL real-browser check (not part of `pytest`). Needs:  pip install playwright && playwright install chromium
Run:  python tests/e2e_browser_check.py [screenshot_dir]"""
import os, subprocess, sys, tempfile, time, json, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
from playwright.sync_api import sync_playwright, expect
tmp = tempfile.mkdtemp(); SHOTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tmp, "shots"); os.makedirs(SHOTS, exist_ok=True)
PORT, SPORT = 5055, 5061; BASE = f"http://127.0.0.1:{PORT}"
env = {**os.environ, "DEVGUARD_DB": os.path.join(tmp, "e2e.db"), "DEVGUARD_LOG": os.path.join(tmp, "s.log"), "DEVGUARD_AUDIT_LOG": os.path.join(tmp, "a.log"), "DEVGUARD_SECRET_KEY": "e2e-secret-key-0123456789abcdef", "SAMPLE_APP_URL": f"http://127.0.0.1:{SPORT}", "MONITOR_INTERVAL": "1", "PYTHONPATH": ROOT}
os.environ.update({k: env[k] for k in ("DEVGUARD_DB", "DEVGUARD_LOG", "DEVGUARD_SECRET_KEY")})
from database import db; from auth import service; db.init(); service.PBKDF2_ITERATIONS = 2000
PW = "E2e-Passw0rd"
for role in ("admin", "engineer", "viewer"): service.create_user(f"{role.title()} User", f"{role}@example.com", PW, role)
procs = [subprocess.Popen([sys.executable, "-c", f"import app; app.app.run(port={PORT}, threaded=True)"], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([sys.executable, "-c", f"from sample_app.app import create_app; create_app().run(port={SPORT})"], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
import urllib.request
for _ in range(50):
    try: urllib.request.urlopen(BASE + "/api/health", timeout=1); break
    except Exception: time.sleep(.2)
results, problems = [], []
def check(name, cond, extra=""):
    results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
try:
  with sync_playwright() as p:
    br = p.chromium.launch()
    def new_page(w=1366, h=860):
        ctx = br.new_context(viewport={"width": w, "height": h}); pg = ctx.new_page()
        pg.on("console", lambda m: problems.append(("console", m.text)) if m.type == "error" else None); pg.on("pageerror", lambda e: problems.append(("pageerror", str(e))))
        return ctx, pg
    def login(pg, role, remember=False):
        pg.goto(BASE + "/login"); pg.fill('input[name=email]', f"{role}@example.com"); pg.fill('input[name=password]', PW)
        if remember: pg.check('input[name=remember]')
        pg.click('button[type=submit]'); pg.wait_for_url(BASE + "/"); pg.wait_for_selector("#nav a")
    nav = lambda pg: [a.inner_text().strip().split("\n")[0] for a in pg.query_selector_all("#nav a")]

    # ---------- anonymous ----------
    ctx, pg = new_page(); pg.goto(BASE + "/"); check("anonymous / redirects to /login", "/login" in pg.url, pg.url)
    check("login page has no dashboard", pg.query_selector("#nav") is None and pg.query_selector("input[name=password]") is not None); pg.screenshot(path=f"{SHOTS}/18-login.png")
    pg.fill('input[name=email]', "viewer@example.com"); pg.fill('input[name=password]', "wrong-Pass1"); pg.click('button[type=submit]'); pg.wait_for_selector(".form-error")
    check("wrong password shows a generic error", "Invalid email or password" in pg.inner_text(".form-error"))
    pg.fill('input[name=password]', "x"); t = pg.get_attribute('input[name=password]', "type"); pg.click("[data-toggle-pw]"); check("show/hide password toggles", t == "password" and pg.get_attribute('input[name=password]', "type") == "text")
    ctx.close()
    ctx, pg = new_page(390, 800); pg.goto(BASE + "/login"); check("login fits a phone (no horizontal scroll)", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")); pg.screenshot(path=f"{SHOTS}/19-login-mobile.png")
    pg.goto(BASE + "/register"); check("register fits a phone", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")); ctx.close()
    ctx, pg = new_page(820, 1000); pg.goto(BASE + "/register"); check("register fits a tablet", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")); ctx.close()

    # ---------- registration through the UI ----------
    ctx, pg = new_page(); pg.goto(BASE + "/register"); pg.fill('input[name=full_name]', "Riley Newcomer"); pg.fill('input[name=email]', "riley@example.com"); pg.fill('input[name=password]', "Secret123"); pg.fill('input[name=confirm_password]', "Secret1234")
    check("live password-mismatch message", pg.is_visible("[data-match-msg]")); pg.screenshot(path=f"{SHOTS}/20-register.png")
    pg.fill('input[name=confirm_password]', "Secret123"); pg.click('button[type=submit]'); pg.wait_for_url(re.compile(r"/login")); check("registration redirects to login with notice", "Account created" in pg.inner_text(".notice"))
    pg.fill('input[name=email]', "riley@example.com"); pg.fill('input[name=password]', "Secret123"); pg.click('button[type=submit]'); pg.wait_for_url(BASE + "/"); pg.wait_for_selector("#nav a")
    check("new registrant is a Viewer", "Viewer" in pg.inner_text("#userBtn") and "Riley Newcomer" in pg.inner_text("#userBtn"))
    ctx.close()

    # ---------- VIEWER ----------
    ctx, pg = new_page(); login(pg, "viewer"); n = nav(pg)
    check("viewer sidebar: 8 pages, no Settings / User Management", len(n) == 8 and "Settings" not in n and "User Management" not in n, n)
    check("viewer: Start/Stop monitoring hidden", not pg.is_visible("#btnStart") and not pg.is_visible("#btnStop")); check("viewer: simulate buttons replaced by read-only note", "read-only" in pg.inner_text("#view"))
    pg.click("#userBtn"); items = [a.inner_text().strip() for a in pg.query_selector_all("#userDrop [role=menuitem]")]; check("viewer profile menu = Profile + Log out", items == ["Profile", "Log out"], items); pg.screenshot(path=f"{SHOTS}/21-profile-menu.png"); pg.keyboard.press("Escape")
    pg.goto(BASE + "/#settings"); pg.wait_for_selector("#nav a"); time.sleep(.5); check("viewer opening #settings falls back to Overview", pg.inner_text("#title") == "Overview")
    st = pg.evaluate("""async () => { const t = document.querySelector('meta[name=csrf-token]').content; const o = {method:'POST', headers:{'X-CSRF-Token': t}};
        return [(await fetch('/api/monitor/start', o)).status, (await fetch('/api/settings')).status, (await fetch('/api/users')).status, (await fetch('/api/incidents/INC-AAAAAAAA/approve', o)).status]; }""")
    check("viewer: direct API calls from the page are 403", st == [403, 403, 403, 403], st)
    for r in ("monitoring", "incidents", "diagnosis", "fixes", "sandbox", "recovery", "analytics"): pg.goto(f"{BASE}/#{r}"); pg.wait_for_selector("#view *"); time.sleep(.3)
    check("viewer can open every read-only page", True)
    # logout + back button
    pg.click("#userBtn"); pg.click("#userDrop button[type=submit]"); pg.wait_for_url(re.compile(r"/login")); check("logout lands on login with message", "signed out" in pg.inner_text(".notice"))
    pg.go_back(); time.sleep(1); check("Back button after logout does NOT show the dashboard", "/login" in pg.url and pg.query_selector("#nav") is None, pg.url)
    pg.goto(BASE + "/"); check("direct URL after logout redirects to login", "/login" in pg.url); ctx.close()

    # ---------- ENGINEER: whole fix workflow in the real UI ----------
    ctx, pg = new_page(); login(pg, "engineer"); n = nav(pg); check("engineer sidebar: 8 pages, no Settings/Users", len(n) == 8 and "Settings" not in n, n)
    check("engineer: Start/Stop visible", pg.is_visible("#btnStart")); pg.click("#btnStart"); pg.wait_for_selector("#pillMon:has-text('Monitoring: ON')", timeout=8000); check("engineer starts monitoring", True)
    pg.click("text=Division by zero"); time.sleep(3); pg.goto(BASE + "/#incidents"); pg.wait_for_selector("#inc-table tbody tr", timeout=15000); pg.click("#inc-table tbody tr button.link"); pg.wait_for_selector("#detail .actions")
    btn = lambda label: pg.locator("#detail .actions button", has_text=label)
    check("engineer: diagnose enabled, approve disabled", btn("Run diagnosis").is_enabled() and btn("Approve fix").is_disabled())
    for label, status in (("Run diagnosis", "AWAITING"), ("Test fix in sandbox", "VERIFICATION"), ("Verify recovery", "RESOLVED")):
        pg.locator("#detail .actions button:not([disabled])", has_text=label).wait_for(timeout=20000); btn(label).click(); time.sleep(2.5)
    pg.wait_for_selector("#detail .badge.green:has-text('RESOLVED')", timeout=30000); check("engineer completes diagnose -> sandbox -> verify to RESOLVED", True)
    check("engineer: Approve stays disabled with explanation", btn("Approve fix").is_disabled() and "Only an Admin" in (btn("Approve fix").get_attribute("title") or "")); pg.screenshot(path=f"{SHOTS}/22-engineer-incident.png")
    pg.click("#btnStop"); pg.wait_for_selector("#pillMon:has-text('Monitoring: OFF')", timeout=8000); check("engineer stops monitoring", True); ctx.close()

    # ---------- ADMIN ----------
    ctx, pg = new_page(); login(pg, "admin", remember=True); n = nav(pg); check("admin sidebar: 10 pages incl. Settings + User Management", len(n) == 10 and "Settings" in n and "User Management" in n, n)
    pg.goto(BASE + "/#incidents"); pg.wait_for_selector("#inc-table tbody tr"); pg.click("#inc-table tbody tr button.link"); pg.wait_for_selector("#detail .actions"); ap = pg.locator("#detail .actions button", has_text="Approve fix"); check("admin: Approve enabled", ap.is_enabled())
    ap.click(); pg.click("#cOk"); pg.wait_for_selector("#detail .badge.green:has-text('Approved')", timeout=10000); check("admin approves the fix", True)
    pg.goto(BASE + "/#settings"); pg.wait_for_selector("#s1 dl"); check("settings page shows 'enabled' authentication", "enabled" in pg.inner_text("#s1").lower() and "no login" not in pg.inner_text("#view").lower()); pg.screenshot(path=f"{SHOTS}/23-settings.png")
    pg.goto(BASE + "/#users"); pg.wait_for_selector("#u-table tbody tr"); check("user table lists the seeded users", pg.locator("#u-table tbody tr").count() == 4, pg.locator("#u-table tbody tr").count())
    hdr = pg.inner_text("#u-table thead"); check("columns: ID, name, email, role, status, registered, last login", all(w in hdr for w in ("ID", "Full name", "Email", "Role", "Status", "Registered", "Last login")))
    me = pg.locator("#u-table tbody tr", has_text="admin@example.com"); check("own row: role/deactivate/delete disabled", me.locator("select").is_disabled() and me.locator("[data-uact=toggle]").is_disabled() and me.locator("[data-uact=delete]").is_disabled())
    pg.click("#u-add"); pg.fill("#udName", "Casey Created"); pg.fill("#udEmail", "casey@example.com"); pg.fill("#udPw", "short"); pg.select_option("#udRole", "engineer"); pg.click("#udSave"); pg.wait_for_selector("#udErr:not([hidden])"); check("add-user dialog shows server validation error", "highlighted" in pg.inner_text("#udErr") or "8 characters" in pg.inner_text("#userDlg"))
    pg.fill("#udPw", "Casey-Pass123"); pg.click("#udSave"); pg.wait_for_selector("#u-table tr:has-text('casey@example.com')"); check("admin adds a user", True); pg.screenshot(path=f"{SHOTS}/24-user-management.png")
    pg.click("#u-add"); pg.fill("#udName", "Dupe"); pg.fill("#udEmail", "CASEY@example.com"); pg.fill("#udPw", "Casey-Pass123"); pg.click("#udSave"); pg.wait_for_selector("#udErr:not([hidden])"); check("duplicate email rejected (409 message)", "already" in pg.inner_text("#userDlg").lower()); pg.click("#udCancel")
    row = lambda e: pg.locator("#u-table tbody tr", has_text=e)
    row("casey@example.com").locator("[data-uact=edit]").click(); pg.fill("#udName", "Casey Renamed"); pg.click("#udSave"); pg.wait_for_selector("#u-table td:has-text('Casey Renamed')"); check("admin edits a user", True)
    row("casey@example.com").locator("select").select_option("viewer"); pg.click("#cOk"); expect(row("casey@example.com").locator("select")).to_have_value("viewer"); check("admin changes a role from the table", row("casey@example.com").locator("select").input_value() == "viewer")
    row("casey@example.com").locator("[data-uact=toggle]").click(); pg.click("#cOk"); pg.wait_for_selector("#u-table tr:has-text('casey@example.com') .badge.red:has-text('Inactive')"); check("admin deactivates a user (confirmation shown)", True)
    row("casey@example.com").locator("[data-uact=toggle]").click(); pg.wait_for_selector("#u-table tr:has-text('casey@example.com') .badge.green:has-text('Active')"); check("admin re-activates a user", True)
    pg.fill("#u-q", "riley"); expect(pg.locator("#u-table tbody tr")).to_have_count(1); check("search filters users", "riley@example.com" in pg.inner_text("#u-table")); pg.fill("#u-q", "")
    pg.select_option("#u-role", "engineer"); expect(pg.locator("#u-table tbody tr")).to_have_count(1); check("role filter works", pg.locator("#u-table tbody tr").count() >= 1); pg.select_option("#u-role", "all")
    expect(pg.locator("#u-table tbody tr")).to_have_count(5)
    row("casey@example.com").locator("[data-uact=delete]").click(); check("delete asks for confirmation", "Permanently delete" in pg.inner_text("#cText")); pg.click("#cNo"); check("cancel keeps the user", row("casey@example.com").count() == 1)
    row("casey@example.com").locator("[data-uact=delete]").click(); pg.click("#cOk"); expect(row("casey@example.com")).to_have_count(0); check("admin deletes a user after confirming", True)
    pg.click("#userBtn"); items = [a.inner_text().strip() for a in pg.query_selector_all("#userDrop [role=menuitem]")]; check("admin profile menu has Profile, Settings, User management, Log out", items == ["Profile", "Settings", "User management", "Log out"], items)
    pg.click("text=Profile"); pg.wait_for_url(BASE + "/profile"); check("profile page shows account and role", "Admin" in pg.inner_text("main") and "admin@example.com" in pg.inner_text("main")); pg.screenshot(path=f"{SHOTS}/25-profile.png")
    ck = ctx.cookies(); sess = [c for c in ck if c["name"] == "devguard_session"][0]; check("session cookie HttpOnly + SameSite=Lax + persistent (remember me)", sess["httpOnly"] and sess["sameSite"] == "Lax" and sess["expires"] > time.time() + 86400 * 10, sess)
    ctx.close()
    # ---------- tablet/mobile dashboard still usable ----------
    ctx, pg = new_page(390, 800); login(pg, "admin"); check("mobile dashboard: no horizontal overflow", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")); pg.click("#userBtn"); check("mobile profile menu opens within the viewport", pg.evaluate("(() => { const r = document.querySelector('#userDrop').getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth; })()")); pg.screenshot(path=f"{SHOTS}/26-mobile-dashboard.png"); ctx.close()
    br.close()
finally:
    for pr in procs: pr.terminate()
bad = [n for n, ok in results if not ok]
csp = [p for p in problems if "Content Security Policy" in p[1] or "Refused" in p[1]]
print(f"\n{len(results) - len(bad)}/{len(results)} browser checks passed; console/page errors: {len(problems)} (CSP violations: {len(csp)})")
for k, m in problems[:10]: print("  ", k, m[:200])
print("screenshots:", SHOTS); sys.exit(1 if bad or csp else 0)
