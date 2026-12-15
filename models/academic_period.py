from datetime import date, datetime, timezone

from extensions import db
from sqlalchemy import text


class AcademicPeriod(db.Model):
    __tablename__ = "academic_periods"

    id = db.Column(db.Integer, primary_key=True)
    academic_year = db.Column(db.String(20), nullable=False)
    semester = db.Column(db.Integer, nullable=False)
    semester_name = db.Column(
        db.String(100),
        default="Academic Semester",
        server_default=text("'Academic Semester'"),
        nullable=False
    )
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    examination_status = db.Column(
        db.String(20),
        default="pending",
        server_default=text("'pending'"),
        nullable=False
    )
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    results = db.relationship("StudentSemesterResult", back_populates="period")
    predictions = db.relationship("PredictionHistory", back_populates="period")

    @property
    def academic_progress_percent(self):
        today = date.today()
        if today <= self.start_date:
            return 0.0
        if today >= self.end_date:
            return 100.0
        total_days = (self.end_date - self.start_date).days
        elapsed_days = (today - self.start_date).days
        return round(elapsed_days * 100 / total_days, 1)

    __table_args__ = (
        db.UniqueConstraint(
            "academic_year", "semester", name="uq_academic_period_year_semester"
        ),
        db.CheckConstraint("semester BETWEEN 1 AND 8", name="ck_period_semester_range"),
        db.CheckConstraint("end_date > start_date", name="ck_period_dates_ordered"),
        db.CheckConstraint(
            "examination_status IN ('pending', 'scheduled', 'completed')",
            name="ck_period_exam_status"
        ),
        db.Index("ix_academic_period_active", "is_active", "start_date"),
    )


class StudentSemesterResult(db.Model):
    __tablename__ = "student_semester_results"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )
    period_id = db.Column(
        db.Integer,
        db.ForeignKey("academic_periods.id", ondelete="RESTRICT"),
        nullable=False
    )
    final_percentage = db.Column(db.Numeric(5, 2), nullable=False)
    gpa = db.Column(db.Numeric(4, 2))
    failed_subjects = db.Column(db.Integer, default=0, nullable=False)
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

    student = db.relationship("Student", backref="semester_results")
    period = db.relationship("AcademicPeriod", back_populates="results")

    __table_args__ = (
        db.UniqueConstraint(
            "student_id", "period_id", name="uq_student_semester_result"
        ),
        db.CheckConstraint(
            "final_percentage >= 0 AND final_percentage <= 100",
            name="ck_semester_result_percentage"
        ),
        db.CheckConstraint("failed_subjects >= 0", name="ck_failed_subjects_nonnegative"),
        db.Index("ix_semester_result_period", "period_id", "final_percentage"),
    )
