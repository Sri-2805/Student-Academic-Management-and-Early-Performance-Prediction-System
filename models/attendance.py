
from datetime import date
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
    )

    student = db.relationship("Student", backref="attendance_records")
    course = db.relationship("Course", backref="attendance_records")
