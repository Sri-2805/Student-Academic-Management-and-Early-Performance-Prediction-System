
from datetime import date, datetime, timezone

from sqlalchemy import func

from extensions import db


class Attendance(db.Model):
    __tablename__ = "attendance"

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

    attendance_date = db.Column(db.Date, default=date.today, nullable=False)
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

    status = db.Column(
        db.Enum("present", "absent", name="attendance_status"),
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "student_id",
            "course_id",
            "attendance_date",
            name="uq_student_course_attendance_date"
        ),
        db.Index("ix_attendance_date", "attendance_date"),
        db.Index("ix_attendance_student_course", "student_id", "course_id"),
    )

    student = db.relationship("Student", backref="attendance_records")
    course = db.relationship("Course", backref="attendance_records")
