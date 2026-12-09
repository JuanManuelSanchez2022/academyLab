"""Tests for enrollment service persistence and concurrency."""

import pytest
import tempfile
import os
import sys
import sqlite3
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth_store
import auth_service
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


def test_create_and_persist(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    assert eid is not None
    e = enrollment_service.get_enrollment(eid)
    assert e is not None
    assert e["status"] == "active"
    assert e["user_id"] == uid
    assert e["course_id"] == "course-1"

def test_list_by_user(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    enrollment_service.create_free_enrollment(uid, None, "course-1")
    enrollment_service.create_free_enrollment(uid, None, "course-2")
    ens = enrollment_service.get_user_enrollments(uid)
    assert len(ens) == 2

def test_expiry(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    # Manually set expiry
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE enrollments SET expires_at = '2020-01-01T00:00:00' WHERE enrollment_id = ?", (eid,))
    conn.commit()
    conn.close()
    # check_access should return None and mark expired
    result = enrollment_service.check_access(uid, "course-1")
    assert result is None
    e = enrollment_service.get_enrollment(eid)
    assert e["status"] == "expired"

def test_revoke(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    assert enrollment_service.revoke_enrollment(eid) is True
    assert enrollment_service.check_access(uid, "course-1") is None

def test_reenroll_after_revoke(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid1 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    enrollment_service.revoke_enrollment(eid1)
    eid2 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    assert eid2 is not None
    assert eid2 != eid1
    assert enrollment_service.check_access(uid, "course-1") is not None

def test_no_duplicate_active(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid1 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    eid2 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    # First should be expired
    e1 = enrollment_service.get_enrollment(eid1)
    assert e1["status"] == "expired"
    # Second should be active
    e2 = enrollment_service.get_enrollment(eid2)
    assert e2["status"] == "active"
    # Only one active
    active = [e for e in enrollment_service.get_user_enrollments(uid) if e["status"] == "active" and e["course_id"] == "course-1"]
    assert len(active) == 1

def test_isolation_between_users(temp_db):
    r1 = auth_service.register("u1@test.com", "SecurePass123!", "User1")
    r2 = auth_service.register("u2@test.com", "SecurePass123!", "User2")
    uid1 = r1["user_id"]
    uid2 = r2["user_id"]
    enrollment_service.create_free_enrollment(uid1, None, "course-1")
    # User2 should have no access
    assert enrollment_service.check_access(uid2, "course-1") is None
    # User1 should have access
    assert enrollment_service.check_access(uid1, "course-1") is not None

def test_persistence_across_connections(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
    # Simulate new connection by re-reading
    e = enrollment_service.get_enrollment(eid)
    assert e is not None
    assert e["status"] == "active"

def test_concurrent_enrollments(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    results = []
    def worker():
        try:
            eid = enrollment_service.create_free_enrollment(uid, None, "course-1")
            results.append(eid)
        except Exception as e:
            results.append(str(e))
    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # All should succeed (last one wins, others expired)
    assert len(results) == 5
    active = [e for e in enrollment_service.get_user_enrollments(uid) if e["status"] == "active" and e["course_id"] == "course-1"]
    assert len(active) == 1

def test_history_preserved(temp_db):
    r = auth_service.register("u@test.com", "SecurePass123!", "User")
    uid = r["user_id"]
    eid1 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    enrollment_service.revoke_enrollment(eid1)
    eid2 = enrollment_service.create_free_enrollment(uid, None, "course-1")
    history = enrollment_service.get_user_enrollments(uid)
    assert len(history) == 2
    statuses = {e["enrollment_id"]: e["status"] for e in history}
    assert statuses[eid1] == "revoked"
    assert statuses[eid2] == "active"