"""GitHub OAuth adapter.

Uses authlib for secure OAuth flow with GitHub.
"""

import os
import secrets
from authlib.integrations.requests_client import OAuth2Session

GITHUB_CLIENT_ID = os.environ.get("GITHUB_CLIENT_ID", "")
GITHUB_CLIENT_SECRET = os.environ.get("GITHUB_CLIENT_SECRET", "")
GITHUB_REDIRECT_URI = os.environ.get("GITHUB_REDIRECT_URI", "http://127.0.0.1:8765/api/auth/github/callback")

GITHUB_AUTHORIZATION_ENDPOINT = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_ENDPOINT = "https://github.com/login/oauth/access_token"
GITHUB_USER_API = "https://api.github.com/user"
GITHUB_EMAILS_API = "https://api.github.com/user/emails"

SCOPES = ["read:user", "user:email"]


def is_configured():
    return bool(GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET)


def create_session():
    return OAuth2Session(
        client_id=GITHUB_CLIENT_ID,
        client_secret=GITHUB_CLIENT_SECRET,
        scope=SCOPES,
        redirect_uri=GITHUB_REDIRECT_URI,
    )


def get_authorization_url(state=None):
    if not is_configured():
        raise ValueError("GitHub OAuth no está configurado. Configure GITHUB_CLIENT_ID y GITHUB_CLIENT_SECRET.")
    session = create_session()
    url, state = session.create_authorization_url(
        GITHUB_AUTHORIZATION_ENDPOINT,
        state=state or secrets.token_urlsafe(32),
    )
    return url, state


def exchange_code_for_token(code, state):
    if not is_configured():
        raise ValueError("GitHub OAuth no está configurado.")
    session = create_session()
    token = session.fetch_token(
        GITHUB_TOKEN_ENDPOINT,
        code=code,
        state=state,
    )
    return token


def get_user_info(access_token):
    import requests
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    resp = requests.get(GITHUB_USER_API, headers=headers, timeout=10)
    resp.raise_for_status()
    user_data = resp.json()

    # Get emails
    emails_resp = requests.get(GITHUB_EMAILS_API, headers=headers, timeout=10)
    emails = emails_resp.json() if emails_resp.ok else []

    # Find primary verified email
    primary_email = None
    email_verified = False
    for e in emails:
        if e.get("primary"):
            primary_email = e.get("email")
            email_verified = e.get("verified", False)
            break
    if not primary_email and emails:
        primary_email = emails[0].get("email")
        email_verified = emails[0].get("verified", False)

    return {
        "id": user_data.get("id"),
        "login": user_data.get("login"),
        "name": user_data.get("name") or user_data.get("login"),
        "email": primary_email,
        "email_verified": email_verified,
    }
