"""Tests for OAuth flows with mocks (no real credentials).

Incluye pruebas de:
- VinculaciÃ³n de state al navegador (browser_id binding)
- ValidaciÃ³n de sesiÃ³n original durante account linking
- PÃ¡gina intermedia de callback OAuth
- Flujo de login OAuth y account linking completo
"""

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


# ============================================================
# ConfiguraciÃ³n de OAuth
# ============================================================

def test_google_not_configured():
    """Google OAuth reports not configured without credentials."""
    import google_oauth
    assert google_oauth.is_configured() is False

def test_github_not_configured():
    """GitHub OAuth reports not configured without credentials."""
    import github_oauth
    assert github_oauth.is_configured() is False

def test_google_auth_url_requires_browser_id():
    """get_google_auth_url requiere browser_id (parÃ¡metro obligatorio)."""
    with pytest.raises(TypeError):
        oauth_service.get_google_auth_url()

def test_github_auth_url_requires_browser_id():
    """get_github_auth_url requiere browser_id (parÃ¡metro obligatorio)."""
    with pytest.raises(TypeError):
        oauth_service.get_github_auth_url()

def test_google_auth_url_with_browser_id(temp_db):
    """get_google_auth_url almacena state con browser_id vinculado."""
    with patch("google_oauth.get_authorization_url", return_value=("https://accounts.google.com/o/oauth2/auth?state=abc", "abc")):
        url, state = oauth_service.get_google_auth_url(browser_id="browser-x-id")
        assert "state=" in url
        stored = [s for s in oauth_service._oauth_states.values() if s["browser_id"] == "browser-x-id"]
        assert len(stored) == 1
        assert stored[0]["provider"] == "google"

def test_github_auth_url_with_browser_id(temp_db):
    """get_github_auth_url almacena state con browser_id vinculado."""
    with patch("github_oauth.get_authorization_url", return_value=("https://github.com/login/oauth/authorize?state=abc", "abc")):
        url, state = oauth_service.get_github_auth_url(browser_id="browser-y-id")
        assert "state=" in url
        stored = [s for s in oauth_service._oauth_states.values() if s["browser_id"] == "browser-y-id"]
        assert len(stored) == 1
        assert stored[0]["provider"] == "github"


# ============================================================
# Browser binding: 4 escenarios crÃ­ticos
# ============================================================

def test_state_created_with_browser_id_callback_without_browser_id_rejected(temp_db):
    """Escenario 1: State con browser_id=A, callback con browser_id=None -> rechazado."""
    oauth_service._oauth_states["state_a"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-a-id",
        "linking_session_id": None,
    }
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "state_a", browser_id=None)

def test_state_created_without_browser_id_callback_with_browser_id_rejected(temp_db):
    """Escenario 2: State sin browser_id no puede almacenarse (rechazado en creaciÃ³n)."""
    with pytest.raises(ValueError, match="browser_id es obligatorio"):
        oauth_service._store_state("state_no_browser", "google", browser_id=None)

def test_state_created_with_browser_id_A_callback_with_browser_id_B_rejected(temp_db):
    """Escenario 4: State con browser_id=A, callback con browser_id=B -> rechazado."""
    oauth_service._oauth_states["state_ab"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-a-id",
        "linking_session_id": None,
    }
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "state_ab", browser_id="browser-b-id")

def test_state_with_same_browser_id_validates(temp_db):
    """Escenario vÃ¡lido: State con browser_id=A, callback con browser_id=A pasa validaciÃ³n de state."""
    oauth_service._oauth_states["state_same"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": None,
    }
    try:
        oauth_service.handle_google_callback("fake_code", "state_same", browser_id="browser-x-id")
    except ValueError as exc:
        # Debe fallar en el intercambio OAuth, no en la validaciÃ³n de state
        assert "Estado OAuth" not in str(exc)
        assert "ID token" in str(exc) or "Google" in str(exc) or "sub" in str(exc)


# ============================================================
# State: invÃ¡lido, expirado, reutilizado, proveedor equivocado
# ============================================================

def test_invalid_state_rejected(temp_db):
    """State invÃ¡lido es rechazado."""
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "invalid_state", browser_id="browser-x-id")

def test_reused_state_rejected(temp_db):
    """State reutilizado es rechazado (consumo de un solo uso)."""
    oauth_service._oauth_states["test_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": None,
    }
    try:
        oauth_service.handle_google_callback("code123", "test_state", browser_id="browser-x-id")
    except Exception:
        pass
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "test_state", browser_id="browser-x-id")

def test_state_expiry(temp_db):
    """State expirado es rechazado."""
    oauth_service._oauth_states["expired_state"] = {
        "provider": "google",
        "created_at": "2020-01-01T00:00:00+00:00",
        "expires_at": "2020-01-01T00:10:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": None,
    }
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "expired_state", browser_id="browser-x-id")

def test_wrong_provider_state_rejected(temp_db):
    """State de proveedor equivocado es rechazado."""
    oauth_service._oauth_states["github_state"] = {
        "provider": "github",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": None,
    }
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "github_state", browser_id="browser-x-id")

def test_legacy_state_without_browser_id_rejected(temp_db):
    """Estado legacy sin browser_id es rechazado (sin compatibilidad hacia atrÃ¡s)."""
    oauth_service._oauth_states["legacy_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": None,
        "redirect_uri": None,
    }
    with pytest.raises(ValueError, match="Estado OAuth"):
        oauth_service.handle_google_callback("code123", "legacy_state", browser_id="browser-x-id")
    assert "legacy_state" not in oauth_service._oauth_states


# ============================================================
# Account linking: validaciÃ³n de sesiÃ³n original
# ============================================================

def test_linking_session_missing_rejected(temp_db):
    """Linking sin auth_session es rechazado."""
    oauth_service._oauth_states["link_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": "user-a",
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": "session-a",
    }
    with pytest.raises(ValueError, match="vinculaci"):
        oauth_service.handle_google_callback("code123", "link_state", browser_id="browser-x-id", auth_session=None)

def test_linking_session_wrong_user_rejected(temp_db):
    """Linking con auth_session de usuario diferente es rechazado."""
    oauth_service._oauth_states["link_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": "user-a",
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": "session-a",
    }
    with pytest.raises(ValueError, match="no corresponde al usuario"):
        oauth_service.handle_google_callback(
            "code123", "link_state", browser_id="browser-x-id",
            auth_session={"user_id": "user-b", "session_id": "session-a"}
        )

def test_linking_session_wrong_session_id_rejected(temp_db):
    """Linking con session_id diferente (sesion revocada) es rechazado."""
    oauth_service._oauth_states["link_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": "user-a",
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": "session-a",
    }
    with pytest.raises(ValueError, match="revocada o expirada"):
        oauth_service.handle_google_callback(
            "code123", "link_state", browser_id="browser-x-id",
            auth_session={"user_id": "user-a", "session_id": "session-b"}
        )

def test_linking_session_valid_passes(temp_db):
    """Linking con auth_session vÃ¡lida pasa validaciÃ³n de sesiÃ³n."""
    oauth_service._oauth_states["link_state"] = {
        "provider": "google",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "user_id": "user-a",
        "redirect_uri": None,
        "browser_id": "browser-x-id",
        "linking_session_id": "session-a",
    }
    try:
        oauth_service.handle_google_callback(
            "fake_code", "link_state", browser_id="browser-x-id",
            auth_session={"user_id": "user-a", "session_id": "session-a"}
        )
    except ValueError as exc:
        assert "Estado OAuth" not in str(exc)
        assert "ID token" in str(exc) or "Google" in str(exc) or "sub" in str(exc)


# ============================================================
# PÃ¡gina intermedia de callback OAuth
# ============================================================

import platform_server

def test_oauth_callback_html_generated():
    """La pÃ¡gina intermedia se genera para ambos callbacks."""
    for path in ("/api/auth/google/callback", "/api/auth/github/callback"):
        html = platform_server._oauth_callback_html(path)
        assert "URLSearchParams" in html
        assert "credentials: \"include\"" in html
        assert "localStorage" not in html

def test_oauth_callback_html_no_secrets_in_body():
    """La pÃ¡gina intermedia no expone cÃ³digo/state en el cuerpo HTML."""
    html = platform_server._oauth_callback_html("/api/auth/google/callback")
    # cÃ³digo y state se leen de window.location.search, no se insertan en el HTML
    assert "params.get" in html


# ============================================================
# Account linking: pruebas de flujo completo (unitarias de servicio)
# ============================================================

def test_link_provider_isolation(temp_db):
    """VinculaciÃ³n de proveedor a usuario funciona."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    identities = oauth_service.get_user_identities(uid)
    assert len(identities) == 1
    assert identities[0]["provider"] == "google"

def test_link_duplicate_provider_rejected(temp_db):
    """No se puede vincular el mismo proveedor dos veces."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    with pytest.raises(ValueError, match="Ya tiene"):
        oauth_service.link_provider(uid, "google", "google-456", "u@test.com", True)

def test_link_identity_to_other_user_rejected(temp_db):
    """No se puede vincular identidad ya vinculada a otra cuenta."""
    r1 = auth_service.register("u1@test.com", "SecurePass123!", "User1")
    r2 = auth_service.register("u2@test.com", "SecurePass123!", "User2")
    uid1 = r1["user_id"]
    uid2 = r2["user_id"]
    oauth_service.link_provider(uid1, "google", "google-123", "u1@test.com", True)
    with pytest.raises(ValueError, match="vinculada"):
        oauth_service.link_provider(uid2, "google", "google-123", "u2@test.com", True)

def test_unlink_last_provider_rejected(temp_db):
    """No se puede desvincular el Único mÃ©todo de autenticaciÃ³n sin contraseÃ±a."""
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
    """Se puede desvincular proveedor si el usuario tiene contraseÃ±a."""
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    oauth_service.link_provider(uid, "google", "google-123", "u@test.com", True)
    oauth_service.unlink_provider(uid, "google")
    identities = oauth_service.get_user_identities(uid)
    assert len(identities) == 0
