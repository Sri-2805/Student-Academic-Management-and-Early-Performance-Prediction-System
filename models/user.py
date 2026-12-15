
from datetime import datetime, timezone

from sqlalchemy import func, text

from extensions import db
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)

    role = db.Column(
        db.Enum("admin", "faculty", "student", name="user_roles"),
        nullable=False
    )

    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )
    must_change_password = db.Column(
        db.Boolean, default=False, server_default=text("0"), nullable=False
    )
    failed_login_attempts = db.Column(
        db.Integer, default=0, server_default=text("0"), nullable=False
    )
    locked_until = db.Column(db.DateTime)
    last_login_at = db.Column(db.DateTime)

    __table_args__ = (
        db.CheckConstraint(
            "failed_login_attempts >= 0",
            name="ck_user_failed_login_attempts_nonnegative"
        ),
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

