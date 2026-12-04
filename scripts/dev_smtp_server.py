"""LOCAL DEVELOPMENT ONLY: a tiny mail catcher so you can try the OTP flow without a Gmail account.
It accepts mail on 127.0.0.1:1025 and PRINTS each message (including the 6-digit code) to THIS terminal. DevGuard itself never prints codes.
Never expose this to a network. Usage:
    python scripts/dev_smtp_server.py
    # in .env:  DEVGUARD_SMTP_HOST=127.0.0.1  DEVGUARD_SMTP_PORT=1025  DEVGUARD_SMTP_TLS=none  DEVGUARD_SMTP_FROM=devguard@localhost
"""
import socketserver, sys

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: (self.wfile.write(s.encode() + b"\r\n"), self.wfile.flush()); w("220 devguard-dev-mail-catcher")
        while True:
            line = self.rfile.readline().decode(errors="replace")
            if not line: return
            c = line[:4].upper()
            if c in ("EHLO", "HELO", "MAIL", "RCPT", "RSET", "NOOP"): w("250 ok")
            elif c == "DATA":
                w("354 end with <CRLF>.<CRLF>"); buf = []
                while True:
                    l = self.rfile.readline().decode(errors="replace")
                    if l in (".\r\n", ""): break
                    buf.append(l[1:] if l.startswith("..") else l)
                print("\n" + "=" * 70 + "\n" + "".join(buf).replace("\r\n", "\n") + "=" * 70, flush=True); w("250 queued")
            elif c == "QUIT": w("221 bye"); return
            else: w("502 not supported")

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True; daemon_threads = True

def serve(port=1025):
    with Server(("127.0.0.1", port), Handler) as s:     # loopback only, on purpose
        print(f"Dev mail catcher listening on 127.0.0.1:{port}. Messages are printed here. Ctrl+C to stop.", flush=True); s.serve_forever()
if __name__ == "__main__":
    try: serve(int(sys.argv[1]) if len(sys.argv) > 1 else 1025)
    except KeyboardInterrupt: pass
