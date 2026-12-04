"""A tiny local OpenID Connect provider for tests. It plays the part of accounts.google.com (discovery document, signing keys, token endpoint) so the REAL
Authlib code path runs end to end: state and nonce checking, the server-side code exchange with the client secret, and ID-token signature / issuer /
audience / expiry validation. Only the remote party is replaced; nothing in DevGuard is bypassed."""
import json, secrets, threading, time
from joserfc import jwt
from joserfc.jwk import RSAKey
from werkzeug.serving import make_server
from werkzeug.wrappers import Request, Response

CLIENT_ID, CLIENT_SECRET = "test-client-id.apps.googleusercontent.com", "GOCSPX-test-secret-not-real"

class FakeGoogle:
    def __init__(self):
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1"})
        self.other_key = RSAKey.generate_key(2048, parameters={"kid": "k1"})      # same kid, different key: a forged signature
        self.codes, self.token_requests, self.fail_token = {}, [], False
        self.server = make_server("127.0.0.1", 0, self._wsgi, threaded=True); self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
    @property
    def metadata_url(self): return self.base + "/.well-known/openid-configuration"
    def stop(self): self.server.shutdown()
    def make_code(self, _nonce, claims=None, sign_with=None, **overrides):
        """What Google would put in the ID token after the person approved. `overrides` replace standard claims (aud, iss, exp, nonce ...)."""
        now = int(time.time()); c = {"iss": self.base, "aud": CLIENT_ID, "sub": "1000000000000000001", "email": "someone@gmail.com", "email_verified": True, "name": "Some One",
                                     "iat": now, "exp": now + 300, "nonce": _nonce}
        c.update(claims or {}); c.update(overrides); c = {k: v for k, v in c.items() if v is not None}
        code = secrets.token_urlsafe(16); self.codes[code] = (c, sign_with or self.key); return code
    def _wsgi(self, environ, start):
        req = Request(environ); p = req.path
        if p == "/.well-known/openid-configuration":
            r = Response(json.dumps({"issuer": self.base, "authorization_endpoint": self.base + "/authorize", "token_endpoint": self.base + "/token", "jwks_uri": self.base + "/jwks",
                                     "response_types_supported": ["code"], "subject_types_supported": ["public"], "id_token_signing_alg_values_supported": ["RS256"],
                                     "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"]}), content_type="application/json")
        elif p == "/jwks": r = Response(json.dumps({"keys": [self.key.as_dict(private=False)]}), content_type="application/json")
        elif p == "/token":
            auth = req.authorization; self.token_requests.append({"user": auth.username if auth else req.form.get("client_id"), "secret": auth.password if auth else req.form.get("client_secret"), "form": dict(req.form)})
            ok = (self.token_requests[-1]["secret"] == CLIENT_SECRET) and req.form.get("code") in self.codes and not self.fail_token
            if not ok: r = Response(json.dumps({"error": "invalid_grant"}), status=400, content_type="application/json")
            else:
                claims, key = self.codes.pop(req.form["code"])
                tok = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, key)
                r = Response(json.dumps({"access_token": "at-" + secrets.token_hex(8), "token_type": "Bearer", "expires_in": 3600, "id_token": tok}), content_type="application/json")
        else: r = Response("not found", status=404)
        return r(environ, start)
