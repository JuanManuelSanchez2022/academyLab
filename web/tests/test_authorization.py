"""Tests for authorization service (deny-by-default)."""

import pytest
import tempfile
import os
os.environ['ACADEMYLAB_DEV_MODE'] = '1'
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth_store
import auth_service
import authorization_service
import enrollment_service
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


def test_anonymous_denied(temp_db):
    assert authorization_service.can_access(None, "course-1")["allowed"] is False

def test_authenticated_no_enrollment_denied(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    assert authorization_service.can_access(uid, "course-1")["allowed"] is False

def test_valid_enrollment_allowed(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    auth_service.verify_email(r["dev_verification_token"])
    enrollment_service.create_free_enrollment(uid, None, "course-1")
    assert authorization_service.can_access(uid, "course-1")["allowed"] is True

def test_expired_enrollment_denied(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    # Manually expire
    import sqlite3
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE enrollments SET expires_at = '2020-01-01T00:00:00' WHERE enrollment_id = ?", (eid,))
    conn.commit()
    conn.close()
    assert authorization_service.can_access(uid, "course-1")["allowed"] is False

def test_revoked_enrollment_denied(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    enrollment_service.revoke_enrollment(eid)
    assert authorization_service.can_access(uid, "course-1")["allowed"] is False

def test_other_user_enrollment_denied(temp_db):
    r1 = auth_service.register("u1@test.com", "SecurePass123!", "User1")
    r2 = auth_service.register("u2@test.com", "SecurePass123!", "User2")
    uid1 = r1["user_id"]
    uid2 = r2["user_id"]
    enrollment_service.create_free_enrollment(uid1, None, "course-1")
    assert authorization_service.can_access(uid2, "course-1")["allowed"] is False

def test_invalid_user_denied(temp_db):
    assert authorization_service.can_access("nonexistent-user", "course-1")["allowed"] is False

def test_require_course_access_raises(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    with pytest.raises(authorization_service.LearningAccessError):
        authorization_service.require_course_access(uid, "course-1")

def test_invalid_params_denied(temp_db):
    assert authorization_service.can_access("", "course-1")["allowed"] is False
    assert authorization_service.can_access("user", "")["allowed"] is False
    assert authorization_service.can_access(None, None)["allowed"] is False
