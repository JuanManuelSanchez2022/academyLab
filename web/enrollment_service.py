"""Enrollment service: manage course enrollments.

Domain: Identity & Authorization. No pedagogical or commercial logic.
Full implementation in Etapa 4.
"""

import uuid
import auth_store


def create_free_enrollment(user_id: str, learner_id: str, course_id: str, level_id: str = "basic") -> str:
    """Create a free enrollment for a user.

    Returns enrollment_id.
    """
    # Placeholder - full implementation in Etapa 4
    enrollment_id = str(uuid.uuid4())
    return enrollment_id


def activate_paid_enrollment(
    user_id: str,
    learner_id: str,
    course_id: str,
    level_id: str,
    payment_order_id: str,
    duration_days: int | None
) -> str:
    """Activate a paid enrollment after payment confirmation.

    Returns enrollment_id.
    """
    # Placeholder - full implementation in Etapa 4
    enrollment_id = str(uuid.uuid4())
    return enrollment_id