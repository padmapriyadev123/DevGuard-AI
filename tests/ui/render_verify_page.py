"""Helper for verify_page.js: registers a user through the real app (SMTP stubbed) and prints the HTML of the verification page."""
import os, sys, tempfile
d = tempfile.mkdtemp(); ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, ROOT)
os.environ.update(DEVGUARD_DB=d + "/t.db", DEVGUARD_AUDIT_LOG=d + "/a", DEVGUARD_APP_LOG=d + "/l", DEVGUARD_SECRET_KEY="x" * 40, DEVGUARD_RATE_LIMIT="0",
                  DEVGUARD_SMTP_HOST="smtp.gmail.com", DEVGUARD_SMTP_FROM="d@gmail.com")
import notifications; notifications._smtp_deliver = lambda msg, strict=False: None          # no network
import app as devguard
c = devguard.app.test_client(); c.get("/login")
with c.session_transaction() as s: tok = s["csrf"]
c.post("/register", data=dict(full_name="Ui Tester", email="ui@example.com", password="Secret123", confirm_password="Secret123", csrf_token=tok))
sys.stdout.write(c.get("/verify-email").get_data(as_text=True))
