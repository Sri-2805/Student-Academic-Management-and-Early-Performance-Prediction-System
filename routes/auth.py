from datetime import timedelta
import hashlib
import smtplib

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for
)
from flask_login import (
    current_user,
    login_required,
    login_user,
    logout_user
)

from extensions import db
from models.password_reset_token import PasswordResetToken
from models.notification import Notification
from models.user import User
from services.accounts import (
    create_password_reset_token,
    email_delivery_configured,
    send_password_reset_email,
    utc_now
)
from services.audit import record_audit

auth_bp = Blueprint("auth", __name__)


def _password_error(password, confirmation):
    if len(password) < 12:
        return "Password must contain at least 12 characters."
    if len(password) > 128:
        return "Password cannot contain more than 128 characters."
    if password != confirmation:
        return "The password confirmation does not match."
    return None


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))

    bootstrap_required = not User.query.filter_by(role="admin").first()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).with_for_update().first()
        now = utc_now()

        if user and user.locked_until and user.locked_until > now:
            record_audit("login_blocked", "user", user.id)
            db.session.commit()
            flash("Invalid username or password.", "danger")
            return render_template(
                "login.html",
                bootstrap_required=bootstrap_required
            ), 401

        if user and user.locked_until and user.locked_until <= now:
            user.failed_login_attempts = 0
            user.locked_until = None

        if user and user.is_active and user.check_password(password):
            user.failed_login_attempts = 0
            user.locked_until = None
            user.last_login_at = now
            record_audit("login_succeeded", "user", user.id)
            db.session.commit()
            login_user(user)
            session.permanent = True
            flash("Login successful.", "success")
            if user.must_change_password:
                return redirect(url_for("auth.change_password"))
            return redirect(url_for("auth.dashboard"))

        if user:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= current_app.config["MAX_LOGIN_ATTEMPTS"]:
                user.locked_until = now + timedelta(
                    minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"]
                )
            record_audit("login_failed", "user", user.id)
        else:
            record_audit(
                "login_failed",
                "user",
                details={"username": username[:100]}
            )
        db.session.commit()
        flash("Invalid username or password.", "danger")
        return render_template(
            "login.html",
            bootstrap_required=bootstrap_required
        ), 401

    return render_template(
        "login.html",
        bootstrap_required=bootstrap_required
    )


@auth_bp.route("/dashboard")
@login_required
def dashboard():
    if current_user.role == "admin":
        return redirect(url_for("admin.dashboard"))
    if current_user.role == "faculty":
        return redirect(url_for("faculty.dashboard"))
    if current_user.role == "student":
        return redirect(url_for("student.dashboard"))

    logout_user()
    flash("Invalid account role.", "danger")
    return redirect(url_for("auth.login"))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    record_audit("logout", "user", current_user.id)
    db.session.commit()
    logout_user()
    flash("You have logged out successfully.", "success")
    return redirect(url_for("auth.login"))


@auth_bp.route("/account/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")

        if not current_user.check_password(current_password):
            flash("Current password is incorrect.", "danger")
        else:
            error = _password_error(password, confirmation)
            if error:
                flash(error, "danger")
            elif current_user.check_password(password):
                flash("Choose a password different from your current password.", "danger")
            else:
                current_user.set_password(password)
                current_user.must_change_password = False
                current_user.failed_login_attempts = 0
                current_user.locked_until = None
                record_audit("password_changed", "user", current_user.id)
                db.session.commit()
                flash("Password updated successfully.", "success")
                return redirect(url_for("auth.dashboard"))

    return render_template("change_password.html")


@auth_bp.route("/account/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email_delivery_configured(current_app):
            flash(
                "Self-service password recovery is not configured. Contact your administrator.",
                "warning"
            )
            return render_template("forgot_password.html"), 503

        user = User.query.filter_by(email=email, is_active=True).first()
        if user:
            token, token_record = create_password_reset_token(
                user,
                current_app.config["PASSWORD_RESET_TOKEN_TTL_MINUTES"]
            )
            db.session.add(token_record)
            reset_path = url_for("auth.reset_password", token=token)
            reset_url = current_app.config["PUBLIC_BASE_URL"] + reset_path
            try:
                send_password_reset_email(
                    current_app,
                    user.email,
                    reset_url,
                    current_app.config["PASSWORD_RESET_TOKEN_TTL_MINUTES"]
                )
                db.session.commit()
            except (OSError, smtplib.SMTPException):
                db.session.rollback()
                current_app.logger.exception("Password reset email delivery failed.")
                flash(
                    "The reset email could not be sent. Please contact your administrator.",
                    "danger"
                )
                return render_template("forgot_password.html"), 503

        flash(
            "If an active account matches that email, password reset instructions have been sent.",
            "info"
        )
        return redirect(url_for("auth.login"))

    return render_template("forgot_password.html")


@auth_bp.route("/account/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    reset_record = PasswordResetToken.query.filter_by(
        token_hash=token_hash
    ).first()
    now = utc_now()

    if (
        not reset_record
        or reset_record.used_at is not None
        or reset_record.expires_at <= now
        or not reset_record.user.is_active
    ):
        flash("This password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        error = _password_error(password, confirmation)
        if error:
            flash(error, "danger")
        elif reset_record.user.check_password(password):
            flash("Choose a password different from the current password.", "danger")
        else:
            user = reset_record.user
            user.set_password(password)
            user.must_change_password = False
            user.failed_login_attempts = 0
            user.locked_until = None
            for existing_token in PasswordResetToken.query.filter(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None)
            ).all():
                existing_token.used_at = now
            record_audit("password_reset", "user", user.id)
            db.session.commit()
            flash("Password updated. You can now sign in.", "success")
            return redirect(url_for("auth.login"))

    return render_template("reset_password.html")


@auth_bp.route("/notifications")
@login_required
def notifications():
    page = max(1, request.args.get("page", 1, type=int))
    records = Notification.query.filter_by(
        user_id=current_user.id,
        delivery_channel="in_app"
    ).order_by(
        Notification.created_at.desc()
    ).paginate(page=page, per_page=25, error_out=False)
    return render_template("notifications.html", notifications=records)


@auth_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notification_id):
    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=current_user.id,
        delivery_channel="in_app"
    ).first()
    if not notification:
        abort(404)
    if notification.read_at is None:
        notification.read_at = utc_now()
        notification.delivery_status = "read"
        db.session.commit()
    return redirect(url_for("auth.notifications"))
