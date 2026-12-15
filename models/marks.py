
from datetime import datetime, timezone

from sqlalchemy import func

from extensions import db


class Mark(db.Model):
    __tablename__ = "marks"

    id = db.Column(db.Integer, primary_key=True)

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )

    assessment_id = db.Column(
        db.Integer,
        db.ForeignKey("assessments.id", ondelete="RESTRICT"),
        nullable=False
    )

    marks_obtained = db.Column(db.Numeric(7, 2), nullable=False)
    recorded_at = db.Column(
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

    __table_args__ = (
        db.UniqueConstraint(
            "student_id",
            "assessment_id",
            name="uq_student_assessment"
        ),
        db.CheckConstraint(
            "marks_obtained >= 0",
            name="ck_marks_nonnegative"
        ),
    )

    student = db.relationship("Student", backref="marks")
    assessment = db.relationship("Assessment", backref="marks")
