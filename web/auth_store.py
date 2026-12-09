"""SQLite persistence for user identity and authentication.

Separated from pedagogical storage (progress_store.py) per domain architecture.
"""

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


DATABASE = Path(__file__).resolve().parent / "data" / "identity.sqlite3"
_lock = threading.RLock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _connect():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(DATABASE), timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


@contextmanager
def _transaction():
    connection = _connect()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    with _lock, _transaction() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT,
                full_name TEXT,
                role TEXT NOT NULL DEFAULT 'student' CHECK(role IN ('student','admin')),
                status TEXT NOT NULL DEFAULT 'pending_verification' CHECK(status IN ('pending_verification','active','suspended','disabled')),
                email_verified_at TEXT,
                password_reset_token_hash TEXT,
                password_reset_expires_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS users_email_idx ON users(email);
            CREATE INDEX IF NOT EXISTS users_role_idx ON users(role);

            CREATE TABLE IF NOT EXISTS user_identities (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                provider TEXT NOT NULL CHECK(provider IN ('google', 'github')),
                provider_user_id TEXT NOT NULL,
                provider_email TEXT,
                email_verified INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_login_at TEXT,
                UNIQUE(provider, provider_user_id)
            );
            CREATE INDEX IF NOT EXISTS user_identities_user_idx ON user_identities(user_id);
            CREATE INDEX IF NOT EXISTS user_identities_provider_idx ON user_identities(provider, provider_user_id);

            CREATE TABLE IF NOT EXISTS enrollments (
                enrollment_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                learner_id TEXT,
                course_id TEXT NOT NULL,
                level_id TEXT NOT NULL DEFAULT 'basic',
                enrollment_type TEXT NOT NULL CHECK(enrollment_type IN ('free', 'paid', 'admin_grant')),
                status TEXT NOT NULL CHECK(status IN ('active', 'expired', 'revoked', 'pending')),
                created_at TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                expires_at TEXT,
                revoked_at TEXT,
                revoked_reason TEXT,
                payment_order_id TEXT
            );
            CREATE INDEX IF NOT EXISTS enrollments_user_course_idx ON enrollments(user_id, course_id, level_id);
            CREATE INDEX IF NOT EXISTS enrollments_status_idx ON enrollments(status);
            CREATE INDEX IF NOT EXISTS enrollments_expires_idx ON enrollments(expires_at);

            CREATE TABLE IF NOT EXISTS user_sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                learner_id TEXT REFERENCES learner_profile(learner_id),
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                ip_address TEXT,
                user_agent TEXT
            );
            CREATE INDEX IF NOT EXISTS user_sessions_user_idx ON user_sessions(user_id);
            CREATE INDEX IF NOT EXISTS user_sessions_learner_idx ON user_sessions(learner_id);
            CREATE INDEX IF NOT EXISTS user_sessions_active_idx ON user_sessions(user_id, revoked_at) WHERE revoked_at IS NULL;

            CREATE TABLE IF NOT EXISTS email_verification_tokens (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT
            );
            CREATE INDEX IF NOT EXISTS evt_user_idx ON email_verification_tokens(user_id);

            CREATE TABLE IF NOT EXISTS admin_audit_log (
                log_id TEXT PRIMARY KEY,
                admin_user_id TEXT NOT NULL REFERENCES users(user_id),
                action TEXT NOT NULL,
                target_type TEXT NOT NULL,
                target_id TEXT,
                details_before TEXT,
                details_after TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS aal_admin_idx ON admin_audit_log(admin_user_id, created_at);
            CREATE INDEX IF NOT EXISTS aal_target_idx ON admin_audit_log(target_type, target_id);
            """
        )


def _ensure_learner_profile_table():
    """Ensure learner_profile has user_id column (migration from progress_store)."""
    # This is handled by progress_store.initialize() which runs first
    pass