
from datetime import datetime, timezone

from sqlalchemy import func

from extensions import db


class Enrollment(db.Model):
    __tablename__ = "enrollments"

    id = db.Column(db.Integer, primary_key=True)

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )

    course_id = db.Column(
        db.Integer,
        db.ForeignKey("courses.id", ondelete="RESTRICT"),
        nullable=False
    )

    academic_year = db.Column(db.String(20), nullable=False)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "student_id",
            "course_id",
            "academic_year",
            name="uq_student_course_year"
        ),
    )

    student = db.relationship("Student", backref="enrollments")
    course = db.relationship("Course", backref="enrollments")
