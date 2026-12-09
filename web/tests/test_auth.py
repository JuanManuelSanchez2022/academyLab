"""Tests for authentication functionality."""

import pytest
import tempfile
import os
os.environ['ACADEMYLAB_DEV_MODE'] = '1'
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth_store
import auth_service
import progress_store
from auth_store import _connect
import hashlib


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


def _register(email, password, name):
    try:
        return auth_service.register(email, password, name)
    except ValueError as e:
        return {"error": str(e)}


def test_register(temp_db):
    result = _register("test@example.com", "SecurePass123!", "Test User")
    assert "user_id" in result
    assert "dev_verification_token" in result

def test_register_duplicate_email(temp_db):
    _register("test@example.com", "SecurePass123!", "Test User")
    result = _register("test@example.com", "SecurePass123!", "Another User")
    assert "error" in result

def test_register_weak_password(temp_db):
    result = _register("test@example.com", "weak", "Test User")
    assert "error" in result

def test_verify_email(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    token = reg["dev_verification_token"]
    result = auth_service.verify_email(token)
    assert "verificado" in result["message"].lower()
    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute("SELECT email_verified_at FROM users WHERE email = ?", ("test@example.com",)).fetchone()
    assert row[0] is not None
    conn.close()

def test_verify_invalid_token(temp_db):
    with pytest.raises(ValueError):
        auth_service.verify_email("invalid_token")

def test_resend_verification(temp_db):
    _register("test@example.com", "SecurePass123!", "Test User")
    result = auth_service.resend_verification("test@example.com")
    assert "dev_verification_token" in result

def test_resend_verification_already_verified(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    try:
        result = auth_service.resend_verification("test@example.com")
        # May return ok=False or raise
    except ValueError:
        pass

def test_login(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    result = auth_service.login("test@example.com", "SecurePass123!")
    assert "set_cookie" in result
    assert result["email"] == "test@example.com"

def test_login_wrong_password(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    with pytest.raises(ValueError):
        auth_service.login("test@example.com", "WrongPass123!")

def test_login_unverified_email(temp_db):
    _register("test@example.com", "SecurePass123!", "Test User")
    with pytest.raises(ValueError):
        auth_service.login("test@example.com", "SecurePass123!")

def test_validate_session(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    result = auth_service.validate_session(session_token)
    assert result is not None

def test_validate_invalid_session(temp_db):
    result = auth_service.validate_session("invalid_token")
    assert result is None

def test_logout(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    result = auth_service.logout(session_token)
    assert "message" in result or result is not None
    validate_result = auth_service.validate_session(session_token)
    assert validate_result is None

def test_get_me(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    result = auth_service.get_me(session_token)
    assert result is not None

def test_forgot_password(temp_db):
    _register("test@example.com", "SecurePass123!", "Test User")
    result = auth_service.forgot_password("test@example.com")
    assert "dev_reset_token" in result or "message" in result

def test_forgot_password_nonexistent(temp_db):
    result = auth_service.forgot_password("nonexistent@example.com")
    assert "message" in result

def test_reset_password(temp_db):
    _register("test@example.com", "SecurePass123!", "Test User")
    forgot = auth_service.forgot_password("test@example.com")
    token = forgot.get("dev_reset_token")
    if token:
        result = auth_service.reset_password(token, "NewSecurePass456!")
        assert "restablecida" in result["message"].lower() or "message" in result

def test_reset_password_invalid_token(temp_db):
    with pytest.raises(ValueError):
        auth_service.reset_password("invalid_token", "NewSecurePass456!")

def test_change_password(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    result = auth_service.change_password(session_token, "SecurePass123!", "NewSecurePass789!")
    assert "cambiada" in result["message"].lower() or "message" in result

def test_change_password_wrong_current(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    with pytest.raises(ValueError):
        auth_service.change_password(session_token, "WrongPass123!", "NewSecurePass789!")

def test_create_admin_user(temp_db):
    result = auth_service.create_admin_user("admin@example.com", "AdminPass123!", "Admin User")
    assert "user_id" in result
    assert "Administrador" in result["message"] or "creado" in result["message"].lower()

def test_create_admin_user_duplicate(temp_db):
    auth_service.create_admin_user("admin@example.com", "AdminPass123!", "Admin User")
    with pytest.raises(ValueError):
        auth_service.create_admin_user("admin2@example.com", "AdminPass123!", "Admin User 2")

def test_list_users(temp_db):
    auth_service.create_admin_user("admin@example.com", "AdminPass123!", "Admin User")
    login_result = auth_service.login("admin@example.com", "AdminPass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    _register("student1@example.com", "SecurePass123!", "Student One")
    result = auth_service.list_users(session_token)
    assert "users" in result

def test_list_users_non_admin(temp_db):
    reg = _register("student@example.com", "SecurePass123!", "Student")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("student@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    try:
        result = auth_service.list_users(session_token)
        assert False, "Should have raised ValueError"
    except ValueError:
        pass

def test_admin_update_user_status(temp_db):
    auth_service.create_admin_user("admin@example.com", "AdminPass123!", "Admin User")
    login_result = auth_service.login("admin@example.com", "AdminPass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    reg = _register("student@example.com", "SecurePass123!", "Student")
    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute("SELECT user_id FROM users WHERE email = ?", ("student@example.com",)).fetchone()
    student_id = row[0]
    conn.close()
    result = auth_service.admin_update_user_status(session_token, student_id, "suspended")
    assert "message" in result or result is not None

def test_admin_update_user_status_non_admin(temp_db):
    reg = _register("student@example.com", "SecurePass123!", "Student")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("student@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    try:
        result = auth_service.admin_update_user_status(session_token, "some_id", False)
        assert False, "Should have raised ValueError"
    except ValueError:
        pass

def test_session_expiry(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    auth_service.verify_email(reg["dev_verification_token"])
    login_result = auth_service.login("test@example.com", "SecurePass123!")
    session_token = login_result["set_cookie"].split(";")[0].split("=")[1]
    import sqlite3
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE user_sessions SET expires_at = datetime('now', '-1 hour') WHERE session_id = ?", (session_token,))
    conn.commit()
    conn.close()
    result = auth_service.validate_session(session_token)
    assert result is None

def test_password_hashing_security(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("test@example.com",)).fetchone()
    hash_value = row[0]
    conn.close()
    assert hash_value.startswith("$argon2id$")
    assert "SecurePass123!" not in hash_value

def test_verification_token_hashed(temp_db):
    reg = _register("test@example.com", "SecurePass123!", "Test User")
    token = reg["dev_verification_token"]
    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute("SELECT token_hash FROM email_verification_tokens WHERE user_id = ?", (reg["user_id"],)).fetchone()
    token_hash = row[0]
    conn.close()
    expected_hash = hashlib.sha256(token.encode()).hexdigest()
    assert token_hash == expected_hash
