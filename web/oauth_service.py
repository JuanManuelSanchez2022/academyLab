"""OAuth service: orchestrates Google and GitHub authentication.

Reuses auth_service and auth_store for user/session management.
"""

import hashlib
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import auth_store
import auth_service
import google_oauth
import github_oauth

# In-memory state store (CSRF protection + PKCE)
_oauth_states = {}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _generate_state():
    return secrets.token_urlsafe(32)


def _store_state(state, provider, redirect_uri=None, user_id=None, browser_id=None, linking_session_id=None):
    if browser_id is None:
        raise ValueError("browser_id es obligatorio para crear un state OAuth.")
    _oauth_states[state] = {
        "provider": provider,
        "created_at": _now(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        "user_id": user_id,
        "redirect_uri": redirect_uri,
        "browser_id": browser_id,
        "linking_session_id": linking_session_id,
    }


def _validate_state(state, browser_id=None):
    if state not in _oauth_states:
        return None
    entry = _oauth_states[state]
    # Check expiry
    expires = datetime.fromisoformat(entry["expires_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) > expires:
        del _oauth_states[state]
        return None
    # Check browser binding (mandatory)
    stored_browser = entry.get("browser_id")
    if stored_browser is None:
        del _oauth_states[state]
        return None
    if browser_id is None or stored_browser != browser_id:
        del _oauth_states[state]
        return None
    return entry


def _consume_state(state, browser_id=None):
    entry = _validate_state(state, browser_id)
    if entry:
        del _oauth_states[state]
    return entry


def get_google_auth_url(browser_id, user_id=None, linking_session_id=None):
    state = _generate_state()
    _store_state(state, "google", user_id=user_id, browser_id=browser_id, linking_session_id=linking_session_id)
    return google_oauth.get_authorization_url(state)


def get_github_auth_url(browser_id, user_id=None, linking_session_id=None):
    state = _generate_state()
    _store_state(state, "github", user_id=user_id, browser_id=browser_id, linking_session_id=linking_session_id)
    return github_oauth.get_authorization_url(state)


def handle_google_callback(code, state, browser_id, auth_session=None):
    state_entry = _consume_state(state, browser_id)
    if not state_entry or state_entry["provider"] != "google":
        raise ValueError("Estado OAuth inválido o expirado.")

    # Account linking: revalidate the original session
    linking_user_id = state_entry.get("user_id")
    linking_session_id = state_entry.get("linking_session_id")
    if linking_user_id:
        if not auth_session:
            raise ValueError("Sesión de vinculación expirada. Inicie sesión nuevamente.")
        if auth_session["user_id"] != linking_user_id:
            raise ValueError("La sesión no corresponde al usuario que inició la vinculación.")
        if auth_session["session_id"] != linking_session_id:
            raise ValueError("La sesión ha sido revocada o expirada.")

    token = google_oauth.exchange_code_for_token(code, state)
    id_token = token.get("id_token")
    if not id_token:
        raise ValueError("No se recibió ID token de Google.")

    claims = google_oauth.verify_id_token(id_token)

    provider_user_id = claims.get("sub")
    email = claims.get("email")
    email_verified = claims.get("email_verified", False)
    full_name = claims.get("name", email or "Usuario Google")

    if not provider_user_id:
        raise ValueError("No se pudo obtener el identificador de Google.")

    # Get or create user
    user = _get_or_create_oauth_user(
        provider="google",
        provider_user_id=provider_user_id,
        email=email,
        email_verified=email_verified,
        full_name=full_name,
        linking_user_id=linking_user_id,
    )

    # Create session
    session_id = str(uuid.uuid4())
    now = auth_store._now()
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=auth_service.AUTH_COOKIE_MAX_AGE)).isoformat()

    with auth_store._lock, auth_store._transaction() as conn:
        # Find linked learner_id
        learner_row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (user["user_id"],),
        ).fetchone()

        conn.execute(
            """
            INSERT INTO user_sessions (session_id, user_id, learner_id, created_at, last_seen_at, expires_at, ip_address, user_agent)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, user["user_id"], learner_row["learner_id"] if learner_row else None, now, now, expires_at, None, None),
        )

    set_cookie = (
        f"{auth_service.AUTH_COOKIE}={session_id}; Path=/; HttpOnly; "
        f"SameSite=Strict; Secure; Max-Age={auth_service.AUTH_COOKIE_MAX_AGE}"
    )

    return {
        "user_id": user["user_id"],
        "email": user.get("email"),
        "full_name": user.get("full_name"),
        "role": user.get("role", "student"),
        "set_cookie": set_cookie,
        "is_linking": bool(linking_user_id),
    }


def handle_github_callback(code, state, browser_id, auth_session=None):
    state_entry = _consume_state(state, browser_id)
    if not state_entry or state_entry["provider"] != "github":
        raise ValueError("Estado OAuth inválido o expirado.")

    # Account linking: revalidate the original session
    linking_user_id = state_entry.get("user_id")
    linking_session_id = state_entry.get("linking_session_id")
    if linking_user_id:
        if not auth_session:
            raise ValueError("Sesión de vinculación expirada. Inicie sesión nuevamente.")
        if auth_session["user_id"] != linking_user_id:
            raise ValueError("La sesión no corresponde al usuario que inició la vinculación.")
        if auth_session["session_id"] != linking_session_id:
            raise ValueError("La sesión ha sido revocada o expirada.")

    token = github_oauth.exchange_code_for_token(code, state)
    access_token = token.get("access_token")
    if not access_token:
        raise ValueError("No se recibió access token de GitHub.")

    user_info = github_oauth.get_user_info(access_token)

    provider_user_id = str(user_info.get("id"))
    email = user_info.get("email")
    email_verified = user_info.get("email_verified", False)
    full_name = user_info.get("name", "Usuario GitHub")

    if not provider_user_id:
        raise ValueError("No se pudo obtener el identificador de GitHub.")

    # Get or create user
    user = _get_or_create_oauth_user(
        provider="github",
        provider_user_id=provider_user_id,
        email=email,
        email_verified=email_verified,
        full_name=full_name,
        linking_user_id=linking_user_id,
    )

    # Create session
    session_id = str(uuid.uuid4())
    now = auth_store._now()
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=auth_service.AUTH_COOKIE_MAX_AGE)).isoformat()

    with auth_store._lock, auth_store._transaction() as conn:
        learner_row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (user["user_id"],),
        ).fetchone()

        conn.execute(
            """
            INSERT INTO user_sessions (session_id, user_id, learner_id, created_at, last_seen_at, expires_at, ip_address, user_agent)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, user["user_id"], learner_row["learner_id"] if learner_row else None, now, now, expires_at, None, None),
        )

    set_cookie = (
        f"{auth_service.AUTH_COOKIE}={session_id}; Path=/; HttpOnly; "
        f"SameSite=Strict; Secure; Max-Age={auth_service.AUTH_COOKIE_MAX_AGE}"
    )

    return {
        "user_id": user["user_id"],
        "email": user.get("email"),
        "full_name": user.get("full_name"),
        "role": user.get("role", "student"),
        "set_cookie": set_cookie,
        "is_linking": bool(linking_user_id),
    }


def _get_or_create_oauth_user(provider, provider_user_id, email, email_verified, full_name, linking_user_id=None):
    """Get existing user or create new one from OAuth identity."""
    with auth_store._lock, auth_store._transaction() as conn:
        # Check if identity already linked
        identity = conn.execute(
            "SELECT user_id FROM user_identities WHERE provider = ? AND provider_user_id = ?",
            (provider, provider_user_id),
        ).fetchone()

        if identity:
            user_id = identity["user_id"]
            # Update last_login_at
            conn.execute(
                "UPDATE user_identities SET last_login_at = ? WHERE provider = ? AND provider_user_id = ?",
                (_now(), provider, provider_user_id),
            )
            # Get user
            user = conn.execute(
                "SELECT user_id, email, full_name, role, status FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if user:
                return dict(user)

        # If linking to existing user
        if linking_user_id:
            # Verify user exists
            existing_user = conn.execute(
                "SELECT user_id, email, full_name, role, status FROM users WHERE user_id = ?",
                (linking_user_id,),
            ).fetchone()
            if not existing_user:
                raise ValueError("Usuario no encontrado para vinculación.")
            # Check if identity already linked to another user
            if identity:
                raise ValueError("Esta identidad ya está vinculada a otra cuenta.")
            # Link identity
            conn.execute(
                """
                INSERT INTO user_identities (id, user_id, provider, provider_user_id, provider_email, email_verified, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), linking_user_id, provider, provider_user_id, email, 1 if email_verified else 0, _now(), _now()),
            )
            return dict(existing_user)

        # Create new user
        # Check if email matches existing user (don't auto-link without verification)
        if email and email_verified:
            existing = conn.execute(
                "SELECT user_id, email, full_name, role, status FROM users WHERE email = ?",
                (email,),
            ).fetchone()
            if existing:
                # Email matches existing user - require explicit linking
                raise ValueError("Ya existe una cuenta con este correo. Inicie sesión y vincule el proveedor desde su perfil.")

        user_id = str(uuid.uuid4())
        learner_id = str(uuid.uuid4())
        now = _now()

        # Create user (no password for OAuth-only users)
        conn.execute(
            """
            INSERT INTO users (user_id, email, password_hash, full_name, role, status, email_verified_at, created_at, updated_at)
            VALUES (?, ?, NULL, ?, 'student', 'active', ?, ?, ?)
            """,
            (user_id, email, full_name, now if email_verified else None, now, now),
        )

        # Create learner_profile
        # Note: progress_store uses different DB, handle separately
        # Create identity link
        conn.execute(
            """
            INSERT INTO user_identities (id, user_id, provider, provider_user_id, provider_email, email_verified, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, provider, provider_user_id, email, 1 if email_verified else 0, now, now),
        )

    # Create learner_profile in progress_store
    import progress_store
    with progress_store._lock, progress_store._transaction() as pconn:
        pconn.execute(
            "INSERT OR IGNORE INTO learner_profile(learner_id, user_id, created_at) VALUES (?, ?, ?)",
            (learner_id, user_id, now),
        )

    # Get user back
    with auth_store._lock, auth_store._transaction() as conn:
        user = conn.execute(
            "SELECT user_id, email, full_name, role, status FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return dict(user)


def link_provider(user_id, provider, provider_user_id, email, email_verified):
    """Link an OAuth provider to an existing user."""
    with auth_store._lock, auth_store._transaction() as conn:
        # Check if provider already linked to this user
        existing = conn.execute(
            "SELECT 1 FROM user_identities WHERE user_id = ? AND provider = ?",
            (user_id, provider),
        ).fetchone()
        if existing:
            raise ValueError(f"Ya tiene {provider} vinculado.")

        # Check if identity already linked to another user
        identity = conn.execute(
            "SELECT user_id FROM user_identities WHERE provider = ? AND provider_user_id = ?",
            (provider, provider_user_id),
        ).fetchone()
        if identity and identity["user_id"] != user_id:
            raise ValueError("Esta identidad ya está vinculada a otra cuenta.")

        conn.execute(
            """
            INSERT INTO user_identities (id, user_id, provider, provider_user_id, provider_email, email_verified, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, provider, provider_user_id, email, 1 if email_verified else 0, _now(), _now()),
        )

    # Audit log
    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            """
            INSERT INTO admin_audit_log (log_id, admin_user_id, action, target_type, target_id, details_after, created_at)
            VALUES (?, ?, ?, 'user', ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, f"link_{provider}", user_id, json.dumps({"provider": provider, "provider_user_id": provider_user_id}), _now()),
        )


def unlink_provider(user_id, provider):
    """Unlink an OAuth provider from a user."""
    with auth_store._lock, auth_store._transaction() as conn:
        # Check if user has password (can't unlink if no password and only one provider)
        user = conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        has_password = user and user["password_hash"]

        providers = conn.execute(
            "SELECT COUNT(*) as cnt FROM user_identities WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        if not has_password and providers["cnt"] <= 1:
            raise ValueError("No puede desvincular el único método de autenticación. Configure una contraseña primero.")

        conn.execute(
            "DELETE FROM user_identities WHERE user_id = ? AND provider = ?",
            (user_id, provider),
        )

    # Audit log
    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            """
            INSERT INTO admin_audit_log (log_id, admin_user_id, action, target_type, target_id, details_after, created_at)
            VALUES (?, ?, ?, 'user', ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, f"unlink_{provider}", user_id, json.dumps({"provider": provider}), _now()),
        )


def get_user_identities(user_id):
    """Get all linked providers for a user."""
    with auth_store._lock, auth_store._transaction() as conn:
        rows = conn.execute(
            "SELECT provider, provider_email, email_verified, created_at, last_login_at FROM user_identities WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
