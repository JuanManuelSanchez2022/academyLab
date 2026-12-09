"""Google OAuth 2.0 / OpenID Connect adapter.

Uses authlib for secure OAuth flow with Google.
"""

import os
import secrets
import requests
from authlib.integrations.requests_client import OAuth2Session
from joserfc import jwk, jwt as joserfc_jwt

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8765/api/auth/google/callback")

GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"

SCOPES = ["openid", "email", "profile"]


def is_configured():
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def create_session():
    return OAuth2Session(
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        scope=SCOPES,
        redirect_uri=GOOGLE_REDIRECT_URI,
    )


def get_authorization_url(state=None):
    if not is_configured():
        raise ValueError("Google OAuth no está configurado. Configure GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET.")
    session = create_session()
    url, state = session.create_authorization_url(
        GOOGLE_AUTHORIZATION_ENDPOINT,
        state=state or secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
    )
    return url, state


def exchange_code_for_token(code, state):
    if not is_configured():
        raise ValueError("Google OAuth no está configurado.")
    session = create_session()
    token = session.fetch_token(
        GOOGLE_TOKEN_ENDPOINT,
        code=code,
        state=state,
    )
    return token


def verify_id_token(id_token):
    """Verify Google ID token and return claims."""
    if not is_configured():
        raise ValueError("Google OAuth no está configurado.")
    # Fetch JWKS
    resp = requests.get(GOOGLE_JWKS_URI, timeout=10)
    resp.raise_for_status()
    jwks = resp.json()
    key_set = jwk.KeySet.import_key_set(jwks)
    # Decode and verify
    token = joserfc_jwt.decode(id_token, key_set)
    claims = token.claims
    # Validate issuer
    if claims.get("iss") not in ("https://accounts.google.com", "accounts.google.com"):
        raise ValueError("Issuer inválido.")
    # Validate audience
    if claims.get("aud") != GOOGLE_CLIENT_ID:
        raise ValueError("Audience inválida.")
    # Validate expiration
    import time
    if claims.get("exp", 0) < time.time():
        raise ValueError("Token expirado.")
    return claims


def get_user_info(access_token):
    resp = requests.get(
        GOOGLE_USERINFO_ENDPOINT,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()
