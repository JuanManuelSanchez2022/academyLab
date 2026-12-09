"""Authorization service: access control for courses.

Domain: Identity & Authorization. No pedagogical or commercial logic.
Determines if a user can access a course based on enrollments.
"""

import auth_store
import auth_service


def can_access(user_id: str, course_id: str, level_id: str = "basic") -> dict:
    """Check if user has active enrollment for course/level.

    Returns: {allowed: bool, reason?: str, enrollment_id?: str, learner_id?: str}
    """
    # This is a placeholder - full implementation in Etapa 4
    # For now, allow access to all courses for authenticated users
    # to not break existing pedagogical flow

    # Get learner_id for the user
    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (user_id,),
        ).fetchone()

    learner_id = row["learner_id"] if row else None

    return {
        "allowed": True,
        "enrollment_id": None,
        "learner_id": learner_id,
    }


def require_course_access(user_id: str, course_id: str, level_id: str = "basic") -> dict:
    """Validate access, raise if not allowed."""
    result = can_access(user_id, course_id, level_id)
    if not result["allowed"]:
        raise auth_store.LearningAccessError(result.get("reason", "Acceso denegado."))
    return result