"""Tests for OAuth flows with mocks (no real credentials)."""

import pytest
import tempfile
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth_store
import auth_service
import oauth_service
import progress_store


@pytest.fixture(scope="function")
def temp_db():
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as f:
        db_path = f.name
    original_auth_db = auth_store.DATABASE
    original_progress_db = progress_store.DATABASE
    auth_store.DATABASE = Path(db_path)
    progress_store.DATABASE = Path(db_path)
    auth_service._rate_limit_register.clear()
    auth_service._rate_limit_login.clear()
    auth_service._rate_limit_reset_request.clear()
    auth_store.initialize()
    progress_store.initialize()
    yield db_path
    auth_store.DATABASE = original_auth_db
    progress_store.DATABASE = original_progress_db
    try:
        os.unlink(db_path)
    except:
        pass


def test_google_not_configured():
    """Google OAuth reports not configured without credentials."""
    import google_oauth
    assert google_oauth.is_configured() is False

def test_github_not_configured():
    """GitHub OAuth reports not configured without credentials."""
    import github_oauth
    assert github_oauth.is_configured() is False

def test_google_auth_url_raises_when_not_configured():
    """get_google_auth_url raises when not configured."""
    with pytest.raises(ValueError, match="no está configurado"):
        oauth_service.get_google_auth_url()

def test_github_auth_url_raises_when_not_configured():
    """get_github_auth_url raises when not configured."""
    with pytest.raises(ValueError, match="no está configurado"):
        oauth_service.get_github_auth_url()

def test_invalid_state_rejected(temp_db):
    """Invalid OAuth state is rejected."""
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "invalid_state")

def test_reused_state_rejected(temp_db):
    """Reused state is rejected."""
    # Store a state manually
    oauth_service._oauth_states["test_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
    }
    # First use consumes it
    try:
        oauth_service.handle_google_callback("code123", "test_state")
    except Exception:
        pass
    # Second use should fail
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "test_state")

def test_state_expiry(temp_db):
    """Expired state is rejected."""
    oauth_service._oauth_states["expired_state"] = {
        "provider": "google",
        "created_at": "2020-01-01T00:00:00+00:00",
        "expires_at": "2020-01-01T00:10:00+00:00",
        "user_id": None,
        "redirect_uri": None,
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "expired_state")

def test_wrong_provider_state_rejected(temp_db):
    """State for wrong provider is rejected."""
    oauth_service._oauth_states["github_state"] = {
        "provider": "github",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "github_state")

def test_link_provider_isolation(temp_db):
    """Linking provider to user works."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    identities = oauth_service.get_user_identities(uid)
    assert len(identities) == 1
    assert identities[0]["provider"] == "google"

def test_link_duplicate_provider_rejected(temp_db):
    """Cannot link same provider twice."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    with pytest.raises(ValueError, match="Ya tiene"):
        oauth_service.link_provider(uid, "google", "google-456", "u@test.com", True)

def test_link_identity_to_other_user_rejected(temp_db):
    """Cannot link identity already linked to another user."""
    r1 = auth_service.register("u1@test.com", "SecurePass123!", "User1")
    r2 = auth_service.register("u2@test.com", "SecurePass123!", "User2")
    uid1 = r1["user_id"]
    uid2 = r2["user_id"]
    oauth_service.link_provider(uid1, "google", "google-123", "u1@test.com", True)
    with pytest.raises(ValueError, match="ya está vinculada"):
        oauth_service.link_provider(uid2, "google", "google-123", "u2@test.com", True)

def test_unlink_last_provider_rejected(temp_db):
    """Cannot unlink last auth method without password."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    # User has no password (OAuth-only) and one provider
    # Set password to None (simulate OAuth-only user)
    import sqlite3
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE users SET password_hash = NULL WHERE user_id = ?", (uid,))
    conn.commit()
    conn.close()
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    with pytest.raises(ValueError, match="No puede desvincular"):
        oauth_service.unlink_provider(uid, "google")

def test_unlink_with_password_allowed(temp_db):
    """Can unlink provider if user has password."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    # User has password from registration
    oauth_service.unlink_provider(uid, "google")
    identities = oauth_service.get_user_identities(uid)
    assert len(identities) == 0