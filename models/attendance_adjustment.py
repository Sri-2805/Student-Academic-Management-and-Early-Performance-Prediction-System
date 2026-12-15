from datetime import datetime, timezone

from extensions import db


class AttendanceAdjustment(db.Model):
    __tablename__ = "attendance_adjustments"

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
    attendance_id = db.Column(
        db.Integer,
        db.ForeignKey("attendance.id", ondelete="SET NULL")
    )
    requested_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL")
    )
    adjustment_type = db.Column(db.String(24), nullable=False)
    status = db.Column(db.String(12), default="pending", nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    sessions = db.Column(db.Integer, default=1, nullable=False)
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    student = db.relationship("Student", backref="attendance_adjustments")
    course = db.relationship("Course")
    attendance = db.relationship("Attendance")
    requested_by = db.relationship("User", foreign_keys=[requested_by_id])
    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])

    __table_args__ = (
        db.CheckConstraint(
            "adjustment_type IN ('medical_exemption', 'condonation')",
            name="ck_attendance_adjustment_type"
        ),
        db.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_attendance_adjustment_status"
        ),
        db.CheckConstraint("sessions > 0", name="ck_adjustment_sessions_positive"),
        db.CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_adjustment_dates_ordered"
        ),
        db.Index("ix_attendance_adjustment_student", "student_id", "status"),
    )
