
from datetime import datetime, timezone

from sqlalchemy import func

from extensions import db


class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False
    )

    register_no = db.Column(db.String(30), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    department = db.Column(db.String(100), nullable=False)
    semester = db.Column(db.Integer, nullable=False)
    phone_number = db.Column(db.String(20))
    gender = db.Column(db.String(24))
    date_of_birth = db.Column(db.Date)
    admission_year = db.Column(db.Integer)
    academic_batch = db.Column(db.String(30))
    section = db.Column(db.String(10))
    profile_image_url = db.Column(db.String(255))
    parent_name = db.Column(db.String(120))
    parent_email = db.Column(db.String(150))
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )

    user = db.relationship("User", backref="student_profile")
