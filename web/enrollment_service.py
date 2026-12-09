"""Enrollment service: manage course enrollments.

Domain: Identity & Authorization. No pedagogical or commercial logic.
"""

import uuid
import auth_store
import auth_service
from datetime import datetime, timezone, timedelta


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def create_free_enrollment(user_id: str, learner_id: str, course_id: str, level_id: str = "basic") -> str:
    """Create a free (permanent) enrollment for a user. Returns enrollment_id."""
    enrollment_id = str(uuid.uuid4())
    now = _now()
    with auth_store._lock, auth_store._transaction() as conn:
        # Deactivate any existing active enrollment for this user/course/level
        conn.execute(
            """UPDATE enrollments SET status = 'expired', revoked_at = ?, revoked_reason = 'superseded'
               WHERE user_id = ? AND course_id = ? AND level_id = ? AND status = 'active'""",
            (now, user_id, course_id, level_id),
        )
        conn.execute(
            """INSERT INTO enrollments (enrollment_id, user_id, learner_id, course_id, level_id,
               enrollment_type, status, created_at, starts_at, expires_at)
               VALUES (?, ?, ?, ?, ?, 'free', 'active', ?, ?, NULL)""",
            (enrollment_id, user_id, learner_id, course_id, level_id, now, now),
        )
    return enrollment_id


def activate_paid_enrollment(
    user_id: str,
    learner_id: str,
    course_id: str,
    level_id: str,
    payment_order_id: str,
    duration_days: int | None,
) -> str:
    """Activate a paid enrollment after payment confirmation. Returns enrollment_id."""
    enrollment_id = str(uuid.uuid4())
    now = _now()
    expires_at = None
    if duration_days:
        expires_at = (datetime.now(timezone.utc) + timedelta(days=duration_days)).isoformat()
    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            """UPDATE enrollments SET status = 'expired', revoked_at = ?, revoked_reason = 'superseded'
               WHERE user_id = ? AND course_id = ? AND level_id = ? AND status = 'active'""",
            (now, user_id, course_id, level_id),
        )
        conn.execute(
            """INSERT INTO enrollments (enrollment_id, user_id, learner_id, course_id, level_id,
               enrollment_type, status, created_at, starts_at, expires_at, payment_order_id)
               VALUES (?, ?, ?, ?, ?, 'paid', 'active', ?, ?, ?, ?)""",
            (enrollment_id, user_id, learner_id, course_id, level_id, now, now, expires_at, payment_order_id),
        )
    return enrollment_id


def get_enrollment(enrollment_id: str) -> dict | None:
    """Get a single enrollment by ID."""
    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT * FROM enrollments WHERE enrollment_id = ?", (enrollment_id,)
        ).fetchone()
        return dict(row) if row else None


def get_user_enrollments(user_id: str) -> list[dict]:
    """Get all enrollments for a user."""
    with auth_store._lock, auth_store._transaction() as conn:
        rows = conn.execute(
            "SELECT * FROM enrollments WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def check_access(user_id: str, course_id: str, level_id: str = "basic") -> dict | None:
    """Check if user has an active, non-expired enrollment for course/level.

    Returns enrollment dict if access granted, None otherwise.
    """
    now = _now()
    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            """SELECT * FROM enrollments
               WHERE user_id = ? AND course_id = ? AND level_id = ?
               AND status = 'active'
               ORDER BY created_at DESC LIMIT 1""",
            (user_id, course_id, level_id),
        ).fetchone()
        if not row:
            return None
        enrollment = dict(row)
        # Check expiry
        if enrollment.get("expires_at"):
            if enrollment["expires_at"] < now:
                # Mark as expired
                conn.execute(
                    "UPDATE enrollments SET status = 'expired' WHERE enrollment_id = ?",
                    (enrollment["enrollment_id"],),
                )
                return None
        return enrollment


def revoke_enrollment(enrollment_id: str, reason: str = "revoked") -> bool:
    """Revoke an enrollment. Returns True if revoked."""
    now = _now()
    with auth_store._lock, auth_store._transaction() as conn:
        cursor = conn.execute(
            "UPDATE enrollments SET status = 'revoked', revoked_at = ?, revoked_reason = ? WHERE enrollment_id = ? AND status = 'active'",
            (now, reason, enrollment_id),
        )
        return cursor.rowcount > 0


def get_expired_enrollments(user_id: str = None) -> list[dict]:
    """Get all expired enrollments, optionally filtered by user."""
    now = _now()
    with auth_store._lock, auth_store._transaction() as conn:
        if user_id:
            rows = conn.execute(
                "SELECT * FROM enrollments WHERE user_id = ? AND status = 'active' AND expires_at IS NOT NULL AND expires_at < ?",
                (user_id, now),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM enrollments WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at < ?",
                (now,),
            ).fetchall()
        return [dict(r) for r in rows]


def expire_stale_enrollments() -> int:
    """Mark all expired enrollments as expired. Returns count."""
    now = _now()
    with auth_store._lock, auth_store._transaction() as conn:
        cursor = conn.execute(
            "UPDATE enrollments SET status = 'expired' WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at < ?",
            (now,),
        )
        return cursor.rowcount