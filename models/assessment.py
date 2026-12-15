
from datetime import datetime, timezone

from sqlalchemy import func, text

from extensions import db


class Assessment(db.Model):
    __tablename__ = "assessments"

    id = db.Column(db.Integer, primary_key=True)

    course_id = db.Column(
        db.Integer,
        db.ForeignKey("courses.id", ondelete="RESTRICT"),
        nullable=False
    )

    title = db.Column(db.String(150), nullable=False)
    category = db.Column(
        db.String(40),
        default="internal",
        server_default=text("'internal'"),
        nullable=False
    )
    max_marks = db.Column(db.Numeric(7, 2), nullable=False)
    assessment_date = db.Column(db.Date, nullable=False)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        db.CheckConstraint("max_marks > 0", name="ck_assessment_max_marks_positive"),
    )

    course = db.relationship("Course", backref="assessments")
