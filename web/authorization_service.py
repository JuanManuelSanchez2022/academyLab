"""Authorization service: access control for courses.

Domain: Identity & Authorization. No pedagogical or commercial logic.
Determines if a user can access a course based on enrollments.
"""

import auth_store
import auth_service
import enrollment_service


class LearningAccessError(Exception):
    pass


def can_access(user_id: str, course_id: str, level_id: str = "basic") -> dict:
    """Check if user has active enrollment for course/level.

    Returns: {allowed: bool, reason: str, enrollment_id: str|None, learner_id: str|None}
    Default: DENY.
    """
    result = {
        "allowed": False,
        "reason": "Acceso denegado.",
        "enrollment_id": None,
        "learner_id": None,
    }

    if not user_id or not course_id or not level_id:
        result["reason"] = "Parametros invalidos."
        return result

    # Verify user exists and is active
    with auth_store._lock, auth_store._transaction() as conn:
        user = conn.execute(
            "SELECT user_id, status FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if not user:
        result["reason"] = "Usuario no encontrado."
        return result
    if user["status"] != "active":
        result["reason"] = "Cuenta no activa."
        return result

    # Get learner_id for user (resolved from persisted relation, not client)
    learner_id = auth_service.get_learner_id_for_user(user_id)
    result["learner_id"] = learner_id

    # Check enrollment (persisted, valid, exact match)
    try:
        enrollment = enrollment_service.check_access(user_id, course_id, level_id)
    except Exception:
        result["reason"] = "Error de base de datos."
        return result

    if not enrollment:
        result["reason"] = "Sin inscripcion valida."
        return result

    result["allowed"] = True
    result["reason"] = "Acceso concedido."
    result["enrollment_id"] = enrollment["enrollment_id"]
    return result


def require_course_access(user_id: str, course_id: str, level_id: str = "basic") -> dict:
    """Validate access, raise if not allowed."""
    result = can_access(user_id, course_id, level_id)
    if not result["allowed"]:
        raise LearningAccessError(result.get("reason", "Acceso denegado."))
    return result
