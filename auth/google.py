"""Google sign-in with Authlib (OpenID Connect, authorization-code flow).

Authlib does the security-critical parts: it generates and checks the `state` (bound to this browser's signed session cookie) and the `nonce`, exchanges
the code on the SERVER with the client secret, downloads Google's signing keys and verifies the ID token's signature, issuer, audience and expiry.
This module only wires it up. The client secret is read from the environment and is never rendered into a page or sent to the browser."""
import logging
import config
from authlib.integrations.flask_client import OAuth

log = logging.getLogger("devguard.google")
_cache = {}
SCOPE = "openid email profile"

def client():
    """The Authlib client for the current settings (built once per distinct settings, so Google's discovery document is not fetched on every request)."""
    from flask import current_app
    key = (config.google_client_id(), config.google_client_secret(), config.google_metadata_url())
    if key not in _cache:
        oauth = OAuth(current_app)
        _cache[key] = oauth.register("google", client_id=key[0], client_secret=key[1], server_metadata_url=key[2],
                                     client_kwargs={"scope": SCOPE, "timeout": 10})
    return _cache[key]
def reset_cache(): _cache.clear()
def redirect_uri(): return config.google_redirect_uri()
