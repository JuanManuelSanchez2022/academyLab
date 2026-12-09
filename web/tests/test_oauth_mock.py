"""Tests for OAuth flows with mocks (no real credentials)."""

import pytest
import tempfile
import os
os.environ['ACADEMYLAB_DEV_MODE'] = '1'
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

def test_google_auth_url_requires_browser_id():
    """get_google_auth_url requires browser_id (mandatory)."""
    with pytest.raises(TypeError):
        oauth_service.get_google_auth_url()

def test_github_auth_url_requires_browser_id():
    """get_github_auth_url requires browser_id (mandatory)."""
    with pytest.raises(TypeError):
        oauth_service.get_github_auth_url()

def test_google_auth_url_with_browser_id(temp_db):
    """get_google_auth_url works with browser_id provided."""
    with patch("google_oauth.get_authorization_url", return_value=("https://accounts.google.com/o/oauth2/auth?state=abc", "abc")):
        url, state = oauth_service.get_google_auth_url(browser_id="browser-x-id")
        assert "state=" in url
        # Verify a state was stored with the correct browser_id
        stored = [s for s in oauth_service._oauth_states.values() if s["browser_id"] == "browser-x-id"]
        assert len(stored) == 1
        assert stored[0]["provider"] == "google"

def test_github_auth_url_with_browser_id(temp_db):
    """get_github_auth_url works with browser_id provided."""
    with patch("github_oauth.get_authorization_url", return_value=("https://github.com/login/oauth/authorize?state=abc", "abc")):
        url, state = oauth_service.get_github_auth_url(browser_id="browser-y-id")
        assert "state=" in url
        stored = [s for s in oauth_service._oauth_states.values() if s["browser_id"] == "browser-y-id"]
        assert len(stored) == 1
        assert stored[0]["provider"] == "github"

def test_invalid_state_rejected(temp_db):
    """Invalid OAuth state is rejected."""
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "invalid_state", browser_id="browser-x-id")

def test_reused_state_rejected(temp_db):
    """Reused state is rejected."""
    oauth_service._oauth_states["test_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
    }
    try:
        oauth_service.handle_google_callback("code123", "test_state", browser_id="browser-x-id")
    except Exception:
        pass
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "test_state", browser_id="browser-x-id")

def test_state_expiry(temp_db):
    """Expired state is rejected."""
    oauth_service._oauth_states["expired_state"] = {
        "provider": "google",
        "created_at": "2020-01-01T00:00:00+00:00",
        "expires_at": "2020-01-01T00:10:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "expired_state", browser_id="browser-x-id")

def test_wrong_provider_state_rejected(temp_db):
    """State for wrong provider is rejected."""
    oauth_service._oauth_states["github_state"] = {
        "provider": "github",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "github_state", browser_id="browser-x-id")

def test_cross_browser_state_rejected(temp_db):
    """State from another browser is rejected (browser_id binding)."""
    oauth_service._oauth_states["browser_a_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-a-id",
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "browser_a_state", browser_id="browser-b-id")

def test_state_created_with_browser_id_callback_without_browser_id_rejected(temp_db):
    """State created with browser_id=A, callback with browser_id=None is rejected."""
    oauth_service._oauth_states["state_a"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-a-id",
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "state_a", browser_id=None)

def test_state_created_without_browser_id_callback_with_browser_id_rejected(temp_db):
    """State created without browser_id cannot be stored (rejected at creation)."""
    with pytest.raises(ValueError, match="browser_id es obligatorio"):
        oauth_service._store_state("state_no_browser", "google", browser_id=None)

def test_state_without_browser_id_is_rejected(temp_db):
    """Legacy state without browser_id is rejected (no backward compatibility)."""
    # Manually insert a state without browser_id (simulating legacy data)
    oauth_service._oauth_states["legacy_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
    }
    with pytest.raises(ValueError, match="inválido o expirado"):
        oauth_service.handle_google_callback("code123", "legacy_state", browser_id="browser-x-id")
    # State should be deleted after failed validation
    assert "legacy_state" not in oauth_service._oauth_states

def test_same_browser_state_validates_state(temp_db):
    """State with matching browser_id passes validation (fails later on OAuth exchange)."""
    oauth_service._oauth_states["matching_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
    }
    try:
        oauth_service.handle_google_callback("fake_code", "matching_state", browser_id="browser-x-id")
    except ValueError as exc:
        assert "inválido o expirado" not in str(exc)
        assert "ID token" in str(exc) or "Google" in str(exc) or "sub" in str(exc)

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
    oauth_service.unlink_provider(uid, "google")
    identities = oauth_service.get_user_identities(uid)
    assert len(identities) == 0
