"""Authentication service: registration, login, sessions, email verification, password reset.

Domain: Identity & Authorization. No pedagogical or commercial logic.
"""

import hashlib
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import argon2
from argon2 import PasswordHasher

import auth_store
import progress_store
import email_service

# Import progress_store to access learner_profile table for migrations
# This avoids circular imports while allowing us to update learner_profile

PH = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)

AUTH_COOKIE = "academylab_auth"
AUTH_COOKIE_MAX_AGE = 30 * 24 * 60 * 60  # 30 days
VERIFICATION_TOKEN_BYTES = 32
VERIFICATION_TOKEN_EXPIRY_HOURS = 24
RESET_TOKEN_BYTES = 32
RESET_TOKEN_EXPIRY_HOURS = 1
RATE_LIMIT_WINDOW = 60  # seconds
RATE_LIMIT_MAX_REQUESTS = 5

# In-memory rate limiting (per IP for register, per email for login/reset)
_rate_limit_register = {}
_rate_limit_login = {}
_rate_limit_reset_request = {}


def link_learner_to_user(user_id: str, learner_id: str) -> dict:
    """Link an anonymous learner profile to an authenticated user account.

    Rules:
    - If learner_profile is unlinked (user_id IS NULL), link it to user_id.
    - If already linked to the same user_id, do nothing (idempotent).
    - If already linked to a different user_id, raise ValueError (no cross-account).
    """
    import progress_store
    with progress_store._lock, progress_store._transaction() as conn:
        learner = conn.execute(
            "SELECT learner_id, user_id FROM learner_profile WHERE learner_id = ?",
            (learner_id,),
        ).fetchone()
        if not learner:
            now = progress_store._now()
            conn.execute(
                "INSERT OR IGNORE INTO learner_profile(learner_id, user_id, created_at) VALUES (?, ?, ?)",
                (learner_id, user_id, now),
            )
            return {"linked": True, "learner_id": learner_id, "user_id": user_id}

        current_user = learner["user_id"]
        if current_user is None:
            conn.execute(
                "UPDATE learner_profile SET user_id = ? WHERE learner_id = ?",
                (user_id, learner_id),
            )
            return {"linked": True, "learner_id": learner_id, "user_id": user_id}
        elif current_user == user_id:
            return {"linked": False, "already_linked": True, "learner_id": learner_id, "user_id": user_id}
        else:
            raise ValueError("Este perfil educativo ya esta asociado a otra cuenta.")



    """Get the learner_id associated with a user account."""
    import progress_store
    with progress_store._lock, progress_store._transaction() as conn:
        row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return row["learner_id"] if row else None
    """Link an anonymous learner profile to an authenticated user account.

    Rules:
    - If learner_profile is unlinked (user_id IS NULL), link it to user_id.
    - If already linked to the same user_id, do nothing (idempotent).
    - If already linked to a different user_id, raise ValueError (no cross-account).
    - If user already has a different learner_profile linked, keep both (multi-profile consolidation).
    """
    import progress_store
    with progress_store._lock, progress_store._transaction() as conn:
        # Check learner_profile exists
        learner = conn.execute(
            "SELECT learner_id, user_id FROM learner_profile WHERE learner_id = ?",
            (learner_id,),
        ).fetchone()
        if not learner:
            # Create learner_profile if it doesn't exist
            now = progress_store._now()
            conn.execute(
                "INSERT OR IGNORE INTO learner_profile(learner_id, user_id, created_at) VALUES (?, ?, ?)",
                (learner_id, user_id, now),
            )
            return {"linked": True, "learner_id": learner_id, "user_id": user_id}

        current_user = learner["user_id"]
        if current_user is None:
            # Unlinked - link it
            conn.execute(
                "UPDATE learner_profile SET user_id = ? WHERE learner_id = ?",
                (user_id, learner_id),
            )
            return {"linked": True, "learner_id": learner_id, "user_id": user_id}
        elif current_user == user_id:
            # Already linked to same user - idempotent
            return {"linked": False, "already_linked": True, "learner_id": learner_id, "user_id": user_id}
        else:
            # Linked to different user - reject
            raise ValueError("Este perfil educativo ya está asociado a otra cuenta.")



def get_learner_id_for_user(user_id: str) -> str | None:
    """Get the learner_id associated with a user account."""
    import progress_store
    with progress_store._lock, progress_store._transaction() as conn:
        row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return row["learner_id"] if row else None
def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _validate_email(email: str) -> bool:
    if not email or len(email) > 254:
        return False
    pattern = r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
    return bool(re.match(pattern, email))


def _validate_password(password: str) -> tuple[bool, str]:
    if not password or len(password) < 12:
        return False, "La contraseña debe tener al menos 12 caracteres."
    if len(password) > 128:
        return False, "La contraseña es demasiado larga."
    # Basic complexity check
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    has_special = any(c in "!@#$%^&*()_+-=[]{}|;:,.<>?" for c in password)
    if not (has_upper and has_lower and has_digit and has_special):
        return False, "La contraseña debe incluir mayúsculas, minúsculas, números y un símbolo."
    return True, ""


def _check_rate_limit(bucket: dict, key: str, max_requests: int, window: int) -> bool:
    now = time.time()
    if key not in bucket:
        bucket[key] = []
    # Clean old entries
    bucket[key] = [t for t in bucket[key] if now - t < window]
    if len(bucket[key]) >= max_requests:
        return False
    bucket[key].append(now)
    return True


def _generate_token(bytes_count: int) -> str:
    return secrets.token_urlsafe(bytes_count)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _verify_token_hash(token: str, token_hash: str) -> bool:
    return hashlib.sha256(token.encode("ascii")).hexdigest() == token_hash


def register(email: str, password: str, full_name: str, client_ip: str = None) -> dict:
    email = _normalize_email(email)

    # Rate limiting
    if not _check_rate_limit(_rate_limit_register, client_ip or "unknown", RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW):
        raise ValueError("Demasiados intentos. Intente nuevamente más tarde.")

    if not _validate_email(email):
        raise ValueError("Formato de correo inválido.")

    valid, msg = _validate_password(password)
    if not valid:
        raise ValueError(msg)

    if not full_name or not full_name.strip():
        raise ValueError("El nombre completo es obligatorio.")

    password_hash = PH.hash(password)
    now = auth_store._now()
    user_id = str(uuid.uuid4())
    learner_id = str(uuid.uuid4())

    with auth_store._lock, auth_store._transaction() as conn:
        # Check if email already exists
        existing = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            # Generic response to prevent enumeration
            raise ValueError("Si el correo no está registrado, recibirá instrucciones.")

        # Create user
        conn.execute(
            """
            INSERT INTO users (user_id, email, password_hash, full_name, role, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'student', 'pending_verification', ?, ?)
            """,
            (user_id, email, password_hash, full_name.strip(), now, now),
        )

        # Create learner_profile entry linked to user
        # Use progress_store's connection to ensure same DB
        pass  # We'll handle this via progress_store connection

    # Create learner_profile in progress_store DB
    with progress_store._lock, progress_store._transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO learner_profile(learner_id, user_id, created_at) VALUES (?, ?, ?)",
            (learner_id, user_id, now),
        )

    # Create verification token
    token = _generate_token(VERIFICATION_TOKEN_BYTES)
    token_hash = _hash_token(token)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=VERIFICATION_TOKEN_EXPIRY_HOURS)).isoformat()

    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            """
            INSERT INTO email_verification_tokens (token_hash, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash, user_id, now, expires_at),
        )

    # TODO: Send verification email
    # For now, return token for development/testing
    return {
        "user_id": user_id,
        "learner_id": learner_id,
        "message": "Cuenta creada. Verifica tu correo electrónico.",
        "dev_verification_token": token,  # Remove in production
    }


def verify_email(token: str) -> dict:
    token_hash = _hash_token(token)
    now = auth_store._now()

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            """
            SELECT user_id, expires_at, used_at FROM email_verification_tokens
            WHERE token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if not row:
            raise ValueError("Token de verificación inválido.")

        if row["used_at"]:
            raise ValueError("Este token ya fue utilizado.")

        if datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")) < datetime.now(timezone.utc):
            raise ValueError("El token de verificación ha expirado.")

        # Mark token as used
        conn.execute(
            "UPDATE email_verification_tokens SET used_at = ? WHERE token_hash = ?",
            (now, token_hash),
        )

        # Update user status
        conn.execute(
            """
            UPDATE users SET status = 'active', email_verified_at = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (now, now, row["user_id"]),
        )

    return {"message": "Correo verificado correctamente. Ya puede iniciar sesión."}


def resend_verification(email: str, client_ip: str = None) -> dict:
    email = _normalize_email(email)

    if not _check_rate_limit(_rate_limit_register, client_ip or "unknown", 3, 3600):  # 3 per hour
        raise ValueError("Si el correo está registrado y pendiente, recibirá un nuevo enlace.")

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT user_id, status FROM users WHERE email = ?",
            (email,),
        ).fetchone()

        if not row or row["status"] != "pending_verification":
            # Generic response
            return {"message": "Si el correo está registrado y pendiente, recibirá un nuevo enlace."}

        # Invalidate previous tokens
        conn.execute(
            "UPDATE email_verification_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now := auth_store._now(), row["user_id"]),
        )

        # Create new token
        token = _generate_token(VERIFICATION_TOKEN_BYTES)
        token_hash = _hash_token(token)
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=VERIFICATION_TOKEN_EXPIRY_HOURS)).isoformat()

        conn.execute(
            """
            INSERT INTO email_verification_tokens (token_hash, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash, row["user_id"], now, expires_at),
        )

    # TODO: Send email
    return {
        "message": "Si el correo está registrado y pendiente, recibirá un nuevo enlace.",
        "dev_verification_token": token,  # Remove in production
    }


def login(email: str, password: str, client_ip: str = None, user_agent: str = None) -> dict:
    email = _normalize_email(email)

    if not _check_rate_limit(_rate_limit_login, email, RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW):
        raise ValueError("Demasiados intentos. Intente nuevamente más tarde.")

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT user_id, password_hash, full_name, role, status, email_verified_at FROM users WHERE email = ?",
            (email,),
        ).fetchone()

        if not row:
            # Generic response to prevent enumeration
            raise ValueError("Credenciales inválidas.")

        try:
            PH.verify(row["password_hash"], password)
        except argon2.exceptions.VerifyMismatchError:
            raise ValueError("Credenciales inválidas.")

        if row["status"] != "active":
            if row["status"] == "pending_verification":
                raise ValueError("Debe verificar su correo electrónico antes de iniciar sesión.")
            elif row["status"] == "suspended":
                raise ValueError("La cuenta está suspendida.")
            elif row["status"] == "disabled":
                raise ValueError("La cuenta está deshabilitada.")
            raise ValueError("La cuenta no está activa.")

        # Create session
        session_id = str(uuid.uuid4())
        now = auth_store._now()
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=AUTH_COOKIE_MAX_AGE)).isoformat()

        # Find linked learner_id
        learner_row = conn.execute(
            "SELECT learner_id FROM learner_profile WHERE user_id = ?",
            (row["user_id"],),
        ).fetchone()

        conn.execute(
            """
            INSERT INTO user_sessions (session_id, user_id, learner_id, created_at, last_seen_at, expires_at, ip_address, user_agent)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, row["user_id"], learner_row["learner_id"] if learner_row else None, now, now, expires_at, client_ip, user_agent),
        )

    set_cookie = (
        f"{AUTH_COOKIE}={session_id}; Path=/; HttpOnly; "
        f"SameSite=Strict; Secure; Max-Age={AUTH_COOKIE_MAX_AGE}"
    )

    return {
        "user_id": row["user_id"],
        "role": row["role"],
        "learner_id": learner_row["learner_id"] if learner_row else None,
            "email": email,
            "full_name": row["full_name"],
            "set_cookie": set_cookie,
    }


def validate_session(session_id: str) -> dict | None:
    if not session_id or not re.fullmatch(r"[0-9a-f-]{36}", session_id):
        return None

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            """
            SELECT s.session_id, s.user_id, s.learner_id, s.expires_at, s.revoked_at,
                   u.role, u.status, u.email, u.full_name
            FROM user_sessions s
            JOIN users u ON u.user_id = s.user_id
            WHERE s.session_id = ?
            """,
            (session_id,),
        ).fetchone()

        if not row:
            return None

        if row["revoked_at"]:
            return None

        expires = row["expires_at"]
        if expires:
            try:
                expires_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
                if expires_dt.tzinfo is None:
                    expires_dt = expires_dt.replace(tzinfo=timezone.utc)
                if expires_dt < datetime.now(timezone.utc):
                    return None
            except ValueError:
                return None

        if row["status"] != "active":
            return None

        # Update last_seen_at
        conn.execute(
            "UPDATE user_sessions SET last_seen_at = ? WHERE session_id = ?",
            (auth_store._now(), session_id),
        )

    return {
        "session_id": row["session_id"],
        "user_id": row["user_id"],
        "learner_id": row["learner_id"],
        "role": row["role"],
        "email": row["email"],
        "full_name": row["full_name"],
    }


def logout(session_id: str) -> dict:
    if not session_id:
        return {"message": "Sesión cerrada."}

    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE session_id = ?",
            (auth_store._now(), session_id),
        )

    return {"message": "Sesión cerrada correctamente."}


def get_me(session_id: str) -> dict | None:
    return validate_session(session_id)


def forgot_password(email: str, client_ip: str = None) -> dict:
    email = _normalize_email(email)

    if not _check_rate_limit(_rate_limit_reset_request, email, 3, 3600):  # 3 per hour
        return {"message": "Si el correo está registrado, recibirá instrucciones para restablecer su contraseña."}

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT user_id, status FROM users WHERE email = ?",
            (email,),
        ).fetchone()

        if not row or row["status"] not in ("active", "pending_verification"):
            return {"message": "Si el correo está registrado, recibirá instrucciones para restablecer su contraseña."}

        # Invalidate previous reset tokens
        conn.execute(
            "UPDATE users SET password_reset_token_hash = NULL, password_reset_expires_at = NULL WHERE user_id = ?",
            (row["user_id"],),
        )

        token = _generate_token(RESET_TOKEN_BYTES)
        token_hash = _hash_token(token)
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=RESET_TOKEN_EXPIRY_HOURS)).isoformat()

        conn.execute(
            """
            UPDATE users SET password_reset_token_hash = ?, password_reset_expires_at = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (token_hash, expires_at, auth_store._now(), row["user_id"]),
        )

    # TODO: Send reset email
    return {
        "message": "Si el correo está registrado, recibirá instrucciones para restablecer su contraseña.",
        "dev_reset_token": token,  # Remove in production
    }


def reset_password(token: str, new_password: str) -> dict:
    valid, msg = _validate_password(new_password)
    if not valid:
        raise ValueError(msg)

    token_hash = _hash_token(token)
    now = auth_store._now()

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            """
            SELECT user_id, password_reset_expires_at FROM users
            WHERE password_reset_token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if not row:
            raise ValueError("Token de restablecimiento inválido.")

        if datetime.fromisoformat(row["password_reset_expires_at"].replace("Z", "+00:00")) < datetime.now(timezone.utc):
            raise ValueError("El token de restablecimiento ha expirado.")

        new_password_hash = PH.hash(new_password)

        conn.execute(
            """
            UPDATE users SET
                password_hash = ?,
                password_reset_token_hash = NULL,
                password_reset_expires_at = NULL,
                updated_at = ?
            WHERE user_id = ?
            """,
            (new_password_hash, now, row["user_id"]),
        )

        # Revoke all sessions for this user
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now, row["user_id"]),
        )

    return {"message": "Contraseña restablecida correctamente. Inicie sesión con su nueva contraseña."}


def change_password(session_id: str, current_password: str, new_password: str) -> dict:
    valid, msg = _validate_password(new_password)
    if not valid:
        raise ValueError(msg)

    session = validate_session(session_id)
    if not session:
        raise ValueError("Sesión inválida o expirada.")

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE user_id = ?",
            (session["user_id"],),
        ).fetchone()

        if not row:
            raise ValueError("Usuario no encontrado.")

        try:
            PH.verify(row["password_hash"], current_password)
        except argon2.exceptions.VerifyMismatchError:
            raise ValueError("Contraseña actual incorrecta.")

        new_password_hash = PH.hash(new_password)
        now = auth_store._now()

        conn.execute(
            """
            UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?
            """,
            (new_password_hash, now, session["user_id"]),
        )

        # Optionally revoke other sessions (keep current)
        conn.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND session_id != ? AND revoked_at IS NULL",
            (now, session["user_id"], session_id),
        )

    return {"message": "Contraseña cambiada correctamente."}


def create_admin_user(email: str, password: str, full_name: str) -> dict:
    """CLI-only function to create the first admin user."""
    email = _normalize_email(email)

    if not _validate_email(email):
        raise ValueError("Formato de correo inválido.")

    valid, msg = _validate_password(password)
    if not valid:
        raise ValueError(msg)

    if not full_name or not full_name.strip():
        raise ValueError("El nombre completo es obligatorio.")

    password_hash = PH.hash(password)
    now = auth_store._now()
    user_id = str(uuid.uuid4())
    learner_id = str(uuid.uuid4())

    with auth_store._lock, auth_store._transaction() as conn:
        existing = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            raise ValueError("El correo ya está registrado.")

        # Check if admin already exists
        admin_exists = conn.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone()
        if admin_exists:
            raise ValueError("Ya existe un administrador. Use la interfaz de administración para crear más.")

        conn.execute(
            """
            INSERT INTO users (user_id, email, password_hash, full_name, role, status, email_verified_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'admin', 'active', ?, ?, ?)
            """,
            (user_id, email, password_hash, full_name.strip(), now, now, now),
        )

    # Create learner_profile in progress_store DB
    with progress_store._lock, progress_store._transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO learner_profile(learner_id, user_id, created_at) VALUES (?, ?, ?)",
            (learner_id, user_id, now),
        )

    # Audit log
    with auth_store._lock, auth_store._transaction() as conn:
        conn.execute(
            """
            INSERT INTO admin_audit_log (log_id, admin_user_id, action, target_type, target_id, details_after, created_at)
            VALUES (?, ?, 'create_admin', 'user', ?, ?, ?)
            """,
            (str(uuid.uuid4()), user_id, user_id, json.dumps({"email": email, "role": "admin"}), now),
        )

    return {
        "user_id": user_id,
        "learner_id": learner_id,
        "message": "Administrador creado correctamente.",
    }


def list_users(admin_session_id: str, limit: int = 50, offset: int = 0) -> dict:
    session = validate_session(admin_session_id)
    if not session or session["role"] != "admin":
        raise ValueError("Acceso denegado.")

    with auth_store._lock, auth_store._transaction() as conn:
        rows = conn.execute(
            """
            SELECT user_id, email, full_name, role, status, email_verified_at, created_at, updated_at
            FROM users ORDER BY created_at DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()

        total = conn.execute("SELECT COUNT(*) as c FROM users").fetchone()["c"]

    return {
        "users": [dict(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def admin_update_user_status(admin_session_id: str, target_user_id: str, new_status: str) -> dict:
    session = validate_session(admin_session_id)
    if not session or session["role"] != "admin":
        raise ValueError("Acceso denegado.")

    if new_status not in ("active", "suspended", "disabled"):
        raise ValueError("Estado inválido.")

    if target_user_id == session["user_id"] and new_status != "active":
        raise ValueError("No puede modificar su propio estado a suspendido o deshabilitado.")

    with auth_store._lock, auth_store._transaction() as conn:
        row = conn.execute("SELECT status, role FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
        if not row:
            raise ValueError("Usuario no encontrado.")

        if row["role"] == "admin" and new_status != "active":
            # Prevent disabling other admins without safeguards
            admin_count = conn.execute("SELECT COUNT(*) as c FROM users WHERE role = 'admin' AND status = 'active'").fetchone()["c"]
            if admin_count <= 1:
                raise ValueError("No se puede deshabilitar al único administrador activo.")

        details_before = json.dumps({"status": row["status"]})
        now = auth_store._now()

        conn.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE user_id = ?",
            (new_status, now, target_user_id),
        )

        # Revoke sessions if suspended/disabled
        if new_status in ("suspended", "disabled"):
            conn.execute(
                "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (now, target_user_id),
            )

        conn.execute(
            """
            INSERT INTO admin_audit_log (log_id, admin_user_id, action, target_type, target_id, details_before, details_after, created_at)
            VALUES (?, ?, 'update_user_status', 'user', ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), session["user_id"], target_user_id, details_before, json.dumps({"status": new_status}), now),
        )

    return {"message": f"Estado actualizado a {new_status}."}
