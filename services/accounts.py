from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import smtplib
import ssl
import secrets

from models.password_reset_token import PasswordResetToken


def email_delivery_configured(app):
    return bool(
        app.config.get("MAIL_SERVER")
        and app.config.get("MAIL_DEFAULT_SENDER")
        and app.config.get("PUBLIC_BASE_URL")
    )


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_password_reset_token(user, lifetime_minutes):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    reset_record = PasswordResetToken(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=utc_now() + timedelta(minutes=lifetime_minutes)
    )
    return token, reset_record


def send_password_reset_email(app, email, reset_url, lifetime_minutes):
    if not app.config.get("MAIL_SERVER") or not app.config.get("MAIL_DEFAULT_SENDER"):
        return False

    message = EmailMessage()
    message["Subject"] = "Reset your Student Academic Prediction password"
    message["From"] = app.config["MAIL_DEFAULT_SENDER"]
    message["To"] = email
    message.set_content(
        "Use this one-time link to activate your account or reset your password. "
        f"It expires in {lifetime_minutes} minutes:\n\n" + reset_url
    )

    with smtplib.SMTP(
        app.config["MAIL_SERVER"],
        app.config["MAIL_PORT"],
        timeout=10
    ) as smtp:
        if app.config["MAIL_USE_TLS"]:
            smtp.starttls(context=ssl.create_default_context())
        if app.config.get("MAIL_USERNAME"):
            smtp.login(
                app.config["MAIL_USERNAME"],
                app.config["MAIL_PASSWORD"] or ""
            )
        smtp.send_message(message)
    return True
