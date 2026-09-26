"""Wikimedia OAuth 1.0a integration using the mwoauth library.

The flow:
  1. /login builds an authorization URL and stores the request token secret
     in the user's Flask session.
  2. The user authorizes on Wikimedia and is redirected back to /login/callback.
  3. /login/callback exchanges the request token for an access token, then
     identifies the user via the unified "centralauth" identity API.
  4. The access token is stored in the session for subsequent authenticated
     API calls against Commons and Wikidata, which share one SUL account.
"""
import requests
from mwoauth import ConsumerToken, Handshaker, AccessToken

import config


def _credential(value):
    """Normalize values copied into Toolforge envvars without logging them."""
    return value.strip().strip('"').strip("'")


def _token_dict(token):
    """Convert mwoauth's named tuple or a session value to a dict."""
    if isinstance(token, dict):
        return {"key": token["key"], "secret": token["secret"]}
    return {"key": token[0], "secret": token[1]}


# ConsumerToken accepts (key, secret).
_consumer = ConsumerToken(
    _credential(config.OAUTH_CONSUMER_KEY),
    _credential(config.OAUTH_CONSUMER_SECRET),
)


def _handshaker():
    return Handshaker(config.WIKIMEDIA_INDEX, _consumer)


def is_configured():
    key = _credential(config.OAUTH_CONSUMER_KEY)
    secret = _credential(config.OAUTH_CONSUMER_SECRET)
    return bool(
        key
        and secret
        and not key.startswith("REPLACE")
        and not secret.startswith("REPLACE")
    )


def authorization_url(callback_url):
    """Return (auth_url, request_token_secret) for the user session."""
    handshaker = _handshaker()
    redirect, request_token = handshaker.initiate(callback_url)
    return redirect, request_token.key, request_token.secret


def complete_login(request_token_key, request_token_secret, response_qs):
    """Exchange the complete OAuth callback query string for an access token."""
    # mwoauth needs the original RequestToken plus the full callback query
    # string, not just the oauth_verifier value.
    from mwoauth import RequestToken

    request_token = RequestToken(request_token_key, request_token_secret)
    handshaker = _handshaker()
    access_token = handshaker.complete(request_token, response_qs)
    return _token_dict(access_token)


def identify(access_token):
    """Return the unified identity dict for the authenticated user."""
    handshaker = _handshaker()
    token = _token_dict(access_token)
    return handshaker.identify(AccessToken(token["key"], token["secret"]))


def authenticated_session(access_token):
    """Return a requests.Session pre-authorized on behalf of the user."""
    s = requests.Session()
    auth = mwoauth_client(access_token)
    s.auth = auth
    s.headers.update({"User-Agent": config.USER_AGENT})
    return s


def mwoauth_client(access_token):
    """Build an OAuth1 client for requests from an access_token dict."""
    import requests_oauthlib

    token = _token_dict(access_token)
    return requests_oauthlib.OAuth1(
        _credential(config.OAUTH_CONSUMER_KEY),
        client_secret=_credential(config.OAUTH_CONSUMER_SECRET),
        resource_owner_key=token["key"],
        resource_owner_secret=token["secret"],
    )
