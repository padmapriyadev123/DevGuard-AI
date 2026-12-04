"""Create the first DevGuard AI administrator (run this on the server, in a terminal).

  python create_admin.py                      interactive: asks for name, email and password (password is hidden)
  python create_admin.py --reset              if the email already exists: make it an admin and set a NEW password

Non-interactive use (scripts / CI): set DEVGUARD_ADMIN_NAME, DEVGUARD_ADMIN_EMAIL and DEVGUARD_ADMIN_PASSWORD as
environment variables. The password is deliberately NOT accepted as a command-line argument (it would show up in
process lists and shell history). Nothing is hardcoded, and the web application can never create an Admin by itself:
public registration always creates a Viewer, and only an existing Admin can promote people.
"""
import argparse, getpass, os, sys
from database import db
from auth import service

def ask(label, secret=False):
    """Prompt for a value. On a real terminal the password is hidden (getpass). When input is piped or redirected (scripts, CI, tests) it is read
    from stdin instead: on Windows getpass ignores stdin and waits for console keystrokes forever, which made non-interactive runs hang."""
    try:
        if secret and sys.stdin.isatty(): return getpass.getpass(label)
        if not sys.stdin.isatty(): print(label, end="", flush=True)
        line = sys.stdin.readline() if not sys.stdin.isatty() else input(label)
        if line == "": raise EOFError
        return line.rstrip("\r\n") if secret else line.strip()
    except (EOFError, KeyboardInterrupt): print("\nNo input available. Aborted."); sys.exit(1)

def main(argv=None):
    ap = argparse.ArgumentParser(description="Create a DevGuard AI administrator account.")
    ap.add_argument("--name"); ap.add_argument("--email")
    ap.add_argument("--reset", action="store_true", help="if the email already exists, make it an active admin and set a new password")
    a = ap.parse_args(argv)
    db.init()
    name = a.name or os.environ.get("DEVGUARD_ADMIN_NAME") or ask("Full name: ")
    email = a.email or os.environ.get("DEVGUARD_ADMIN_EMAIL") or ask("Email address: ")
    pw = os.environ.get("DEVGUARD_ADMIN_PASSWORD")
    if not pw:
        pw = ask("Password (hidden): ", secret=True)
        if pw != ask("Confirm password: ", secret=True): print("Passwords do not match. Nothing was created."); return 1
    try:
        email_n = service.clean_email(email)
        if service.get_by_email(email_n):
            if not a.reset: print(f"An account for {email_n} already exists. Use --reset to make it an administrator with a new password."); return 1
            service.reset_account(email_n, pw, None, "admin"); print(f"Account {email_n} is now an active administrator with the new password. Existing sessions were ended."); return 0
        u = service.create_user(name, email_n, pw, "admin", True)
    except service.AuthError as e:
        print("Error:", e.message, *(f"\n  - {k}: {v}" for k, v in e.fields.items())); return 1
    print(f"Administrator created: {u['full_name']} <{u['email']}> (id {u['id']}). You can now sign in at http://127.0.0.1:5000/login"); return 0

if __name__ == "__main__": sys.exit(main())
