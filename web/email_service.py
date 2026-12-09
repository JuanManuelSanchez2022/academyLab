"""Email service abstraction for verification and password reset emails.

Dev mode (no SMTP configured): logs token and returns it for testing.
Production mode (SMTP configured): sends email, never returns token.
"""

import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


def _is_dev_mode():
    return os.environ.get("ACADEMYLAB_DEV_MODE", "").lower() in ("1", "true", "yes")


def send_verification_email(email: str, token: str) -> bool:
    if _is_dev_mode():
        # Dev mode: log token, don't send real email
        print(f"[DEV] Verification token for {email}: {token}")
        return True
    # Production: send via SMTP
    smtp_host = os.environ.get("SMTP_HOST")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_pass = os.environ.get("SMTP_PASS", "")
    from_addr = os.environ.get("SMTP_FROM", smtp_user)
    try:
        msg = MIMEMultipart()
        msg["From"] = from_addr
        msg["To"] = email
        msg["Subject"] = "Verifica tu correo - academyLab"
        body = f"Tu token de verificacion: {token}\n\nEste enlace expira en 24 horas."
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            if smtp_user:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True
    except Exception:
        return False


def send_reset_email(email: str, token: str) -> bool:
    if _is_dev_mode():
        print(f"[DEV] Reset token for {email}: {token}")
        return True
    smtp_host = os.environ.get("SMTP_HOST")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_pass = os.environ.get("SMTP_PASS", "")
    from_addr = os.environ.get("SMTP_FROM", smtp_user)
    try:
        msg = MIMEMultipart()
        msg["From"] = from_addr
        msg["To"] = email
        msg["Subject"] = "Restablecer contrasena - academyLab"
        body = f"Tu token de restablecimiento: {token}\n\nEste enlace expira en 1 hora."
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.starttls()
            if smtp_user:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True
    except Exception:
        return False


def is_dev_mode():
    return _is_dev_mode()
