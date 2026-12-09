"""Tests for progress linking between anonymous learner and authenticated user."""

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


@pytest.fixture(scope="function")
def temp_db():
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as f:
        db_path = f.name

    original_auth_db = auth_store.DATABASE
    original_progress_db = progress_store.DATABASE
    auth_store.DATABASE = Path(db_path)
    progress_store.DATABASE = Path(db_path)

    # Reset rate limiters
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


def create_anonymous_learner(db_path):
    """Create an anonymous learner with some progress."""
    import sqlite3
    conn = sqlite3.connect(db_path)
    learner_id = "learner-test-001"
    now = "2026-01-01T00:00:00"
    conn.execute("INSERT INTO learner_profile(learner_id, created_at) VALUES (?, ?)", (learner_id, now))
    # Create a session
    session_hash = "hash123"
    conn.execute("INSERT INTO learner_session(session_hash, learner_id, created_at, last_seen_at) VALUES (?, ?, ?, ?)",
                 (session_hash, learner_id, now, now))
    # Add course progress
    conn.execute("INSERT INTO course_progress(learner_id, course_id, status, started_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                 (learner_id, "course-1", "in_progress", now, now))
    # Add module progress
    conn.execute("INSERT INTO module_progress(learner_id, course_id, module_id, status, updated_at) VALUES (?, ?, ?, ?, ?)",
                 (learner_id, "course-1", "mod-1", "completed", now))
    # Add exercise progress
    conn.execute("INSERT INTO exercise_progress(learner_id, course_id, module_id, exercise_id, passed, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (learner_id, "course-1", "mod-1", "ex-1", 1, now))
    # Add learning attempt
    conn.execute("INSERT INTO learning_attempt(attempt_id, learner_id, course_id, module_id, activity_id, activity_type, attempt_number, score_percent, passed, status, answers_json, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 ("att-1", learner_id, "course-1", "mod-1", "act-1", "exercise", 1, 85.0, 1, "passed", "{}", "{}", now))
    # Add competency award
    conn.execute("INSERT INTO competency_award(learner_id, competency_id, course_id, awarded_at, attempt_id) VALUES (?, ?, ?, ?, ?)",
                 (learner_id, "comp-1", "course-1", now, "att-1"))
    # Add evidence
    conn.execute("INSERT INTO evidence(evidence_id, learner_id, course_id, attempt_id, kind, summary, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 ("ev-1", learner_id, "course-1", "att-1", "proof", "summary", "{}", now))
    conn.commit()
    conn.close()
    return learner_id


def count_progress(db_path, learner_id):
    """Count all progress records for a learner."""
    import sqlite3
    conn = sqlite3.connect(db_path)
    counts = {}
    for table in ["course_progress", "module_progress", "exercise_progress", "learning_attempt", "competency_award", "evidence"]:
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE learner_id = ?", (learner_id,)).fetchone()[0]
    # Check user_id in learner_profile
    row = conn.execute("SELECT user_id FROM learner_profile WHERE learner_id = ?", (learner_id,)).fetchone()
    counts["user_id"] = row[0] if row else None
    conn.close()
    return counts


def test_anonymous_to_user_linking(temp_db):
    """Case 1: Anonymous learner with active routes linked to user."""
    learner_id = create_anonymous_learner(temp_db)
    before = count_progress(temp_db, learner_id)

    # Create user
    result = auth_service.register("user@test.com", "SecurePass123!", "Test User")
    user_id = result["user_id"]

    # Link
    link_result = auth_service.link_learner_to_user(user_id, learner_id)
    assert link_result["linked"] is True

    after = count_progress(temp_db, learner_id)
    assert after["user_id"] == user_id
    # Progress unchanged
    for key in ["course_progress", "module_progress", "exercise_progress", "learning_attempt", "competency_award", "evidence"]:
        assert before[key] == after[key], f"{key} changed: {before[key]} -> {after[key]}"


def test_idempotent_linking(temp_db):
    """Case 3: Linking twice is idempotent."""
    learner_id = create_anonymous_learner(temp_db)
    result = auth_service.register("user@test.com", "SecurePass123!", "Test User")
    user_id = result["user_id"]

    r1 = auth_service.link_learner_to_user(user_id, learner_id)
    assert r1["linked"] is True

    r2 = auth_service.link_learner_to_user(user_id, learner_id)
    assert r2["linked"] is False
    assert r2["already_linked"] is True

    # Progress unchanged
    counts = count_progress(temp_db, learner_id)
    assert counts["course_progress"] == 1


def test_cross_account_rejection(temp_db):
    """Case 4: Reject linking to different user."""
    learner_id = create_anonymous_learner(temp_db)
    r1 = auth_service.register("user1@test.com", "SecurePass123!", "User One")
    r2 = auth_service.register("user2@test.com", "SecurePass123!", "User Two")
    user1_id = r1["user_id"]
    user2_id = r2["user_id"]

    # Link to user1
    auth_service.link_learner_to_user(user1_id, learner_id)
    before = count_progress(temp_db, learner_id)

    # Try to link to user2 - should fail
    with pytest.raises(ValueError, match="asociado a otra"):
        auth_service.link_learner_to_user(user2_id, learner_id)

    after = count_progress(temp_db, learner_id)
    assert after["user_id"] == user1_id
    # Progress unchanged
    for key in ["course_progress", "module_progress", "exercise_progress", "learning_attempt", "competency_award", "evidence"]:
        assert before[key] == after[key]


def test_link_nonexistent_learner(temp_db):
    """Linking a nonexistent learner creates the profile."""
    result = auth_service.register("user@test.com", "SecurePass123!", "Test User")
    user_id = result["user_id"]

    link_result = auth_service.link_learner_to_user(user_id, "nonexistent-learner")
    assert link_result["linked"] is True

    # Verify it was created
    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute("SELECT user_id FROM learner_profile WHERE learner_id = ?", ("nonexistent-learner",)).fetchone()
    assert row[0] == user_id
    conn.close()


def test_get_learner_id_for_user(temp_db):
    """Get learner_id associated with a user."""
    learner_id = create_anonymous_learner(temp_db)
    result = auth_service.register("user@test.com", "SecurePass123!", "Test User")
    user_id = result["user_id"]

    auth_service.link_learner_to_user(user_id, learner_id)

    found = auth_service.get_learner_id_for_user(user_id)
    assert found == learner_id

    # Non-existent user
    assert auth_service.get_learner_id_for_user("nonexistent-user") is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
