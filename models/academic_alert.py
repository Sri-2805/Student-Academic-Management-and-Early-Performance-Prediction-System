from datetime import datetime, timezone

from extensions import db


class AcademicAlert(db.Model):
    __tablename__ = "academic_alerts"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )
    period_id = db.Column(
        db.Integer,
        db.ForeignKey("academic_periods.id", ondelete="RESTRICT")
    )
    prediction_id = db.Column(
        db.Integer,
        db.ForeignKey("prediction_history.id", ondelete="SET NULL")
    )
    assigned_faculty_id = db.Column(
        db.Integer,
        db.ForeignKey("faculty.id", ondelete="SET NULL")
    )
    category = db.Column(db.String(40), nullable=False)
    severity = db.Column(db.String(12), nullable=False)
    status = db.Column(db.String(24), default="new", nullable=False)
    title = db.Column(db.String(160), nullable=False)
    details = db.Column(db.JSON, nullable=False)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    student = db.relationship("Student", backref="academic_alerts")
    period = db.relationship("AcademicPeriod")
    prediction = db.relationship("PredictionHistory", back_populates="alerts")
    assigned_faculty = db.relationship("Faculty")
    support_actions = db.relationship("StudentSupportAction", back_populates="alert")

    __table_args__ = (
        db.CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="ck_academic_alert_severity"
        ),
        db.CheckConstraint(
            "status IN ('new', 'reviewed', 'support_initiated', 'resolved')",
            name="ck_academic_alert_status"
        ),
        db.Index("ix_academic_alert_status", "status", "severity", "created_at"),
        db.Index("ix_academic_alert_student", "student_id", "created_at"),
    )


class StudentSupportAction(db.Model):
    __tablename__ = "student_support_actions"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )
    alert_id = db.Column(
        db.Integer,
        db.ForeignKey("academic_alerts.id", ondelete="SET NULL")
    )
    created_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL")
    )
    action_type = db.Column(db.String(60), nullable=False)
    notes = db.Column(db.Text, nullable=False)
    follow_up_date = db.Column(db.Date)
    completed_at = db.Column(db.DateTime)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    student = db.relationship("Student", backref="support_actions")
    alert = db.relationship("AcademicAlert", back_populates="support_actions")
    created_by = db.relationship("User")

    __table_args__ = (
        db.Index("ix_support_action_student", "student_id", "created_at"),
        db.Index("ix_support_action_followup", "follow_up_date", "completed_at"),
    )
