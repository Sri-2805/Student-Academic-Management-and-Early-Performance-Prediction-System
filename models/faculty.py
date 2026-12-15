
from datetime import datetime, timezone

from sqlalchemy import func

from extensions import db


class Faculty(db.Model):
    __tablename__ = "faculty"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False
    )

    faculty_code = db.Column(db.String(30), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    department = db.Column(db.String(100), nullable=False)
    phone_number = db.Column(db.String(20))
    designation = db.Column(db.String(60))
    specialization = db.Column(db.String(100))
    qualification = db.Column(db.String(120))
    experience_years = db.Column(db.Integer)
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

    user = db.relationship("User", backref="faculty_profile")
    course_assignments = db.relationship(
        "FacultyCourseAssignment",
        back_populates="faculty",
        order_by="FacultyCourseAssignment.assigned_at.desc()"
    )

    __table_args__ = (
        db.CheckConstraint(
            "experience_years IS NULL OR experience_years BETWEEN 0 AND 60",
            name="ck_faculty_experience_range"
        ),
    )
