
import csv
import os
import secrets
import subprocess
from datetime import datetime

import click
from flask import Flask, flash, redirect, request, url_for
from flask_login import current_user, logout_user
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from config import Config
from extensions import db, login_manager, migrate, csrf


def create_app(config_overrides=None):

    app = Flask(__name__)

    # Load configuration
    app.config.from_object(Config)
    if config_overrides:
        app.config.update(config_overrides)
    if app.config["MAX_LOGIN_ATTEMPTS"] < 1:
        raise ValueError("MAX_LOGIN_ATTEMPTS must be greater than zero.")
    if app.config["LOGIN_LOCKOUT_MINUTES"] < 1:
        raise ValueError("LOGIN_LOCKOUT_MINUTES must be greater than zero.")
    if app.config["PASSWORD_RESET_TOKEN_TTL_MINUTES"] < 1:
        raise ValueError("PASSWORD_RESET_TOKEN_TTL_MINUTES must be greater than zero.")

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    # Import database models
    import models

    # Import application routes
    from routes.auth import auth_bp
    from routes.admin import admin_bp
    from routes.faculty import faculty_bp
    from routes.student import student_bp

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(faculty_bp)
    app.register_blueprint(student_bp)

    from commands.demo_seed import register_demo_seed_command
    register_demo_seed_command(app)

    @app.cli.command("train-models")
    def train_models_command():
        """Compare and activate models using completed historical outcomes."""
        from ml.training import train_and_compare
        from services.audit import record_audit

        try:
            results = train_and_compare(app.instance_path)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        record_audit(
            "academic_models_trained",
            "model_version",
            details={"model_count": len(results)}
        )
        db.session.commit()
        click.echo(
            f"Compared {len(results)} models using grouped student holdout."
        )

    @app.cli.command("run-predictions")
    def run_predictions_command():
        """Generate checkpoint predictions from currently active models."""
        from ml.predictions import run_predictions
        from services.audit import record_audit

        try:
            result = run_predictions(app.instance_path)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        record_audit(
            "academic_predictions_generated",
            "prediction_history",
            details=result
        )
        db.session.commit()
        click.echo(
            f"Created {result['created']} predictions; "
            f"updated {result['actuals_updated']} actual outcomes."
        )

    @app.before_request
    def require_password_change():
        if current_user.is_authenticated and not current_user.is_active:
            logout_user()
            flash("This account is inactive. Contact your administrator.", "warning")
            if request.endpoint != "auth.login":
                return redirect(url_for("auth.login"))
        if (
            current_user.is_authenticated
            and current_user.must_change_password
            and request.endpoint not in {
                "auth.change_password",
                "auth.logout",
                "static"
            }
        ):
            return redirect(url_for("auth.change_password"))

    # Home route
    @app.route("/")
    def home():
        return redirect(url_for("auth.login"))

    @app.context_processor
    def notification_badge():
        if not current_user.is_authenticated:
            return {"unread_notification_count": 0}
        from models.notification import Notification

        unread_count = Notification.query.filter_by(
            user_id=current_user.id,
            delivery_channel="in_app",
            read_at=None
        ).count()
        return {"unread_notification_count": unread_count}

    @app.cli.command("create-admin")
    def create_admin():
        """Create the first administrator using an interactively entered password."""
        from models.user import User
        from services.audit import record_audit

        if User.query.filter_by(role="admin").first():
            raise click.ClickException(
                "An administrator already exists; bootstrap creation is disabled."
            )

        username = click.prompt("Administrator username").strip()
        email = click.prompt("Administrator email").strip().lower()
        password = click.prompt(
            "Administrator password",
            hide_input=True,
            confirmation_prompt=True
        )
        if len(password) < 12 or len(password) > 128:
            raise click.ClickException(
                "Password must contain between 12 and 128 characters."
            )
        if not username or not email:
            raise click.ClickException("Username and email are required.")
        if User.query.filter(or_(User.username == username, User.email == email)).first():
            raise click.ClickException("That username or email is already in use.")

        user = User(
            username=username,
            email=email,
            role="admin",
            is_active=True,
            must_change_password=False
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        record_audit("admin_bootstrapped", "user", user.id)
        db.session.commit()
        click.echo("Administrator account created.")

    @app.cli.command("export-activation-codes")
    def export_activation_codes():
        """Create private, one-time activation links for pending accounts."""
        from models.password_reset_token import PasswordResetToken
        from models.user import User
        from services.accounts import create_password_reset_token, utc_now
        from services.audit import record_audit

        base_url = app.config.get("PUBLIC_BASE_URL")
        if not base_url:
            raise click.ClickException(
                "Set PUBLIC_BASE_URL before exporting activation links."
            )

        users = User.query.filter_by(
            is_active=True,
            must_change_password=True
        ).order_by(User.id).all()
        if not users:
            raise click.ClickException("There are no accounts awaiting activation.")

        export_root = os.path.join(app.instance_path, "activation_exports")
        os.makedirs(export_root, exist_ok=True)
        export_dir = os.path.join(
            export_root,
            datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(4)
        )
        os.mkdir(export_dir)

        try:
            if os.name == "nt":
                identity = subprocess.run(
                    ["whoami"],
                    check=True,
                    capture_output=True,
                    text=True
                ).stdout.strip()
                subprocess.run(
                    [
                        "icacls",
                        export_dir,
                        "/inheritance:r",
                        "/grant:r",
                        f"{identity}:(OI)(CI)F",
                        "*S-1-5-18:(OI)(CI)F",
                        "*S-1-5-32-544:(OI)(CI)F"
                    ],
                    check=True,
                    capture_output=True,
                    text=True
                )
            else:
                os.chmod(export_dir, 0o700)
        except (OSError, subprocess.SubprocessError) as error:
            raise click.ClickException(
                f"Could not secure the activation export directory: {error}"
            ) from error

        now = utc_now()
        expires_minutes = app.config["PASSWORD_RESET_TOKEN_TTL_MINUTES"]
        output_path = os.path.join(export_dir, "activation-links.csv")
        temporary_path = output_path + ".tmp"
        try:
            with open(temporary_path, "x", newline="", encoding="utf-8") as output:
                if os.name != "nt":
                    os.chmod(temporary_path, 0o600)
                writer = csv.writer(output)
                writer.writerow(["username", "email", "activation_url"])
                for user in users:
                    for old_token in PasswordResetToken.query.filter(
                        PasswordResetToken.user_id == user.id,
                        PasswordResetToken.used_at.is_(None)
                    ).all():
                        old_token.used_at = now
                    token, token_record = create_password_reset_token(
                        user,
                        expires_minutes
                    )
                    db.session.add(token_record)
                    writer.writerow([
                        user.username,
                        user.email,
                        f"{base_url}/account/reset-password/{token}"
                    ])
                record_audit(
                    "activation_links_exported",
                    "user",
                    details={"account_count": len(users)}
                )
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_path, output_path)
            db.session.commit()
        except OSError as error:
            db.session.rollback()
            for path in (temporary_path, output_path):
                if os.path.exists(path):
                    os.remove(path)
            raise click.ClickException(
                f"Could not write the activation export: {error}"
            ) from error
        except (csv.Error, SQLAlchemyError):
            db.session.rollback()
            for path in (temporary_path, output_path):
                if os.path.exists(path):
                    os.remove(path)
            raise

        click.echo(
            f"Exported {len(users)} activation links to {output_path}. "
            f"Links expire in {expires_minutes} minutes; distribute the file "
            "privately and delete it when no longer needed."
        )

    return app


# Create Flask application
app = create_app()


# Run application
if __name__ == "__main__":
    app.run(debug=True)

