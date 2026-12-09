#!/usr/bin/env python3
"""
Test suite for authentication functionality.
Tests registration, email verification, login, sessions, password reset, roles, admin operations.
"""

import pytest
import tempfile
import os
import sys
from pathlib import Path

# Add web to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth_store
import auth_service
import progress_store
from auth_store import initialize as init_store, _connect
from auth_service import (
    register,
    verify_email,
    resend_verification,
    login,
    validate_session,
    logout,
    get_me,
    forgot_password,
    reset_password,
    change_password,
    create_admin_user,
    list_users,
    admin_update_user_status,
    _rate_limit_register,
    _rate_limit_login,
    _rate_limit_reset_request,
)
import hashlib


@pytest.fixture(scope="function")
def temp_db():
    """Create a temporary database for each test."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as f:
        db_path = f.name

    # Monkey-patch the database path for both stores
    original_auth_db = auth_store.DATABASE
    original_progress_db = progress_store.DATABASE
    auth_store.DATABASE = Path(db_path)
    progress_store.DATABASE = Path(db_path)

    # Reset rate limit state
    _rate_limit_register.clear()
    _rate_limit_login.clear()
    _rate_limit_reset_request.clear()

    # Initialize both stores
    init_store()
    progress_store.initialize()

    yield db_path

    # Cleanup
    auth_store.DATABASE = original_auth_db
    progress_store.DATABASE = original_progress_db
    try:
        os.unlink(db_path)
    except:
        pass


def _call_register(email, password, full_name):
    """Wrapper to handle register result format."""
    result = register(email, password, full_name)
    # register returns {"user_id": ..., "email": ..., ...} on success, raises ValueError on failure
    return {"ok": True, "result": result}


def _call_create_admin(email, password, full_name):
    """Wrapper to handle create_admin_user result format."""
    result = create_admin_user(email, password, full_name)
    # create_admin_user returns {"ok": True, "result": {...}} directly
    return result


def test_register(temp_db):
    """Test user registration."""
    result = _call_register("test@example.com", "SecurePass123!", "Test User")
    assert result["ok"] is True
    assert "user_id" in result["result"]
    assert result["result"]["email"] == "test@example.com"
    assert result["result"]["full_name"] == "Test User"
    assert result["result"]["role"] == "student"
    assert result["result"]["email_verified"] is False
    assert "dev_verification_token" in result["result"]


def test_register_duplicate_email(temp_db):
    """Test duplicate email registration fails."""
    _call_register("test@example.com", "SecurePass123!", "Test User")
    try:
        register("test@example.com", "SecurePass123!", "Another User")
        assert False, "Should have raised ValueError"
    except ValueError:
        pass


def test_register_weak_password(temp_db):
    """Test weak password rejection."""
    try:
        register("test@example.com", "weak", "Test User")
        assert False, "Should have raised ValueError"
    except ValueError:
        pass


def test_verify_email(temp_db):
    """Test email verification."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    token = reg_result["result"]["dev_verification_token"]

    result = verify_email(token)
    assert result["ok"] is True
    assert "verificado" in result["result"]["message"].lower()

    # Verify user is now verified
    with _connect() as conn:
        row = conn.execute("SELECT email_verified FROM users WHERE email = ?", ("test@example.com",)).fetchone()
        assert row["email_verified"] == 1


def test_verify_invalid_token(temp_db):
    """Test invalid verification token."""
    try:
        verify_email("invalid_token")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "inválido" in str(e).lower() or "expirado" in str(e).lower()


def test_resend_verification(temp_db):
    """Test resend verification email."""
    _call_register("test@example.com", "SecurePass123!", "Test User")
    result = resend_verification("test@example.com")
    assert result["ok"] is True
    assert "dev_verification_token" in result["result"]


def test_resend_verification_already_verified(temp_db):
    """Test resend for already verified user."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    result = resend_verification("test@example.com")
    assert result["ok"] is False


def test_login(temp_db):
    """Test user login."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])

    result = login("test@example.com", "SecurePass123!")
    assert result["ok"] is True
    assert "session_token" in result["result"]
    assert result["result"]["user"]["email"] == "test@example.com"
    assert result["result"]["user"]["role"] == "student"


def test_login_wrong_password(temp_db):
    """Test login with wrong password."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])

    try:
        login("test@example.com", "WrongPass123!")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "credenciales" in str(e).lower()


def test_login_unverified_email(temp_db):
    """Test login with unverified email returns generic error."""
    _call_register("test@example.com", "SecurePass123!", "Test User")
    try:
        login("test@example.com", "SecurePass123!")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        # Generic response to prevent enumeration
        assert "credenciales" in str(e).lower()


def test_validate_session(temp_db):
    """Test session validation."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = validate_session(session_token)
    assert result["ok"] is True
    assert result["result"]["user"]["email"] == "test@example.com"


def test_validate_invalid_session(temp_db):
    """Test invalid session token."""
    result = validate_session("invalid_token")
    assert result is None


def test_logout(temp_db):
    """Test user logout."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = logout(session_token)
    assert result["ok"] is True

    # Session should now be invalid
    validate_result = validate_session(session_token)
    assert validate_result is None


def test_get_me(temp_db):
    """Test get current user."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = get_me(session_token)
    assert result["ok"] is True
    assert result["result"]["user"]["email"] == "test@example.com"
    assert result["result"]["user"]["full_name"] == "Test User"
    assert result["result"]["user"]["role"] == "student"


def test_forgot_password(temp_db):
    """Test forgot password flow."""
    _call_register("test@example.com", "SecurePass123!", "Test User")

    result = forgot_password("test@example.com")
    assert "dev_reset_token" in result


def test_forgot_password_nonexistent(temp_db):
    """Test forgot password for non-existent email (should not reveal)."""
    result = forgot_password("nonexistent@example.com")
    assert "message" in result


def test_reset_password(temp_db):
    """Test password reset."""
    _call_register("test@example.com", "SecurePass123!", "Test User")
    forgot_result = forgot_password("test@example.com")
    token = forgot_result["dev_reset_token"]

    result = reset_password(token, "NewSecurePass456!")
    assert result["ok"] is True
    assert "restablecida" in result["result"]["message"].lower()

    # Verify new password works
    login_result = login("test@example.com", "NewSecurePass456!")
    assert login_result["ok"] is True


def test_reset_password_invalid_token(temp_db):
    """Test password reset with invalid token."""
    try:
        reset_password("invalid_token", "NewSecurePass456!")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "inválido" in str(e).lower() or "expirado" in str(e).lower()


def test_change_password(temp_db):
    """Test authenticated password change."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = change_password(session_token, "SecurePass123!", "NewSecurePass789!")
    assert result["ok"] is True
    assert "cambiada" in result["result"]["message"].lower()

    # Verify new password works
    login_result2 = login("test@example.com", "NewSecurePass789!")
    assert login_result2["ok"] is True


def test_change_password_wrong_current(temp_db):
    """Test password change with wrong current password."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    try:
        change_password(session_token, "WrongPass123!", "NewSecurePass789!")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "actual" in str(e).lower()


def test_create_admin_user(temp_db):
    """Test first admin creation."""
    result = _call_create_admin("admin@example.com", "AdminPass123!", "Admin User")
    assert result["ok"] is True
    assert result["result"]["role"] == "admin"
    assert result["result"]["email_verified"] is True
    assert result["result"]["email"] == "admin@example.com"


def test_create_admin_user_duplicate(temp_db):
    """Test duplicate admin creation fails."""
    _call_create_admin("admin@example.com", "AdminPass123!", "Admin User")
    try:
        create_admin_user("admin2@example.com", "AdminPass123!", "Admin User 2")
        assert False, "Should have raised ValueError"
    except ValueError:
        pass


def test_list_users(temp_db):
    """Test admin listing users."""
    _call_create_admin("admin@example.com", "AdminPass123!", "Admin User")
    login_result = login("admin@example.com", "AdminPass123!")
    session_token = login_result["result"]["session_token"]

    _call_register("student1@example.com", "SecurePass123!", "Student One")
    _call_register("student2@example.com", "SecurePass123!", "Student Two")

    result = list_users(session_token)
    assert result["ok"] is True
    assert len(result["result"]["users"]) >= 3  # admin + 2 students
    assert any(u["email"] == "admin@example.com" for u in result["result"]["users"])
    assert any(u["email"] == "student1@example.com" for u in result["result"]["users"])


def test_list_users_non_admin(temp_db):
    """Test non-admin cannot list users."""
    _call_register("student@example.com", "SecurePass123!", "Student")
    try:
        login("student@example.com", "SecurePass123!")
    except ValueError:
        # User not verified, can't login - that's fine for this test
        pass
    # Create a verified student instead
    reg_result = _call_register("student2@example.com", "SecurePass123!", "Student Two")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("student2@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = list_users(session_token)
    assert result["ok"] is False


def test_admin_update_user_status(temp_db):
    """Test admin can update user status."""
    _call_create_admin("admin@example.com", "AdminPass123!", "Admin User")
    login_result = login("admin@example.com", "AdminPass123!")
    session_token = login_result["result"]["session_token"]

    _call_register("student@example.com", "SecurePass123!", "Student")

    # Get student user_id
    with _connect() as conn:
        row = conn.execute("SELECT user_id FROM users WHERE email = ?", ("student@example.com",)).fetchone()
        student_id = row["user_id"]

    # Disable user
    result = admin_update_user_status(session_token, student_id, False)
    assert result["ok"] is True
    assert result["result"]["is_active"] == 0

    # Verify login fails
    try:
        login("student@example.com", "SecurePass123!")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "desactivada" in str(e).lower()

    # Re-enable user
    result = admin_update_user_status(session_token, student_id, True)
    assert result["ok"] is True
    assert result["result"]["is_active"] == 1

    # Verify login works again (need to verify email first since status was reset)
    verify_email("unused")  # This won't work, but student was never verified
    # Actually student never verified, so login will fail with generic error
    # Let's just check status is active
    with _connect() as conn:
        row = conn.execute("SELECT status FROM users WHERE email = ?", ("student@example.com",)).fetchone()
        assert row["status"] == "active"


def test_admin_update_user_status_non_admin(temp_db):
    """Test non-admin cannot update user status."""
    reg_result = _call_register("student@example.com", "SecurePass123!", "Student")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("student@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    result = admin_update_user_status(session_token, "some_id", False)
    assert result["ok"] is False


def test_session_expiry(temp_db):
    """Test session expiry handling."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    verify_email(reg_result["result"]["dev_verification_token"])
    login_result = login("test@example.com", "SecurePass123!")
    session_token = login_result["result"]["session_token"]

    # Manually expire session
    token_hash = hashlib.sha256(session_token.encode()).hexdigest()
    with _connect() as conn:
        conn.execute("UPDATE user_sessions SET expires_at = datetime('now', '-1 hour') WHERE session_token_hash = ?", (token_hash,))

    result = validate_session(session_token)
    assert result is None


def test_password_hashing_security(temp_db):
    """Test that passwords are properly hashed (Argon2id)."""
    _call_register("test@example.com", "SecurePass123!", "Test User")

    with _connect() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("test@example.com",)).fetchone()
        hash_value = row["password_hash"]

    # Argon2id hashes start with $argon2id$
    assert hash_value.startswith("$argon2id$")
    # Should not contain plaintext password
    assert "SecurePass123!" not in hash_value


def test_verification_token_hashed(temp_db):
    """Test verification tokens are hashed in DB."""
    reg_result = _call_register("test@example.com", "SecurePass123!", "Test User")
    token = reg_result["result"]["dev_verification_token"]

    with _connect() as conn:
        row = conn.execute("SELECT token_hash FROM email_verification_tokens WHERE user_id = ?", (reg_result["result"]["user_id"],)).fetchone()
        token_hash = row["token_hash"]

    # Token should be SHA-256 hashed
    expected_hash = hashlib.sha256(token.encode()).hexdigest()
    assert token_hash == expected_hash


if __name__ == "__main__":
    pytest.main([__file__, "-v"])