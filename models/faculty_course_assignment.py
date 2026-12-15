from datetime import datetime, timezone

from sqlalchemy import func

from extensions import db


class FacultyCourseAssignment(db.Model):
    __tablename__ = "faculty_course_assignments"

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(
        db.Integer,
        db.ForeignKey("courses.id", ondelete="RESTRICT"),
        nullable=False
    )
    faculty_id = db.Column(
        db.Integer,
        db.ForeignKey("faculty.id", ondelete="RESTRICT"),
        nullable=False
    )
    assigned_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL")
    )
    is_primary = db.Column(
        db.Boolean,
        default=True,
        server_default="1",
        nullable=False
    )
    assigned_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        server_default=func.now(),
        nullable=False
    )
    unassigned_at = db.Column(db.DateTime)
    reason = db.Column(db.String(250))

    course = db.relationship("Course", back_populates="faculty_assignments")
    faculty = db.relationship("Faculty", back_populates="course_assignments")
    assigned_by = db.relationship("User")

    __table_args__ = (
        db.UniqueConstraint(
            "course_id",
            "faculty_id",
            "assigned_at",
            name="uq_course_faculty_assignment_event"
        ),
        db.CheckConstraint(
            "unassigned_at IS NULL OR unassigned_at >= assigned_at",
            name="ck_assignment_dates_ordered"
        ),
        db.Index(
            "ix_faculty_course_assignment_current",
            "course_id",
            "unassigned_at",
            "is_primary"
        ),
        db.Index(
            "ix_faculty_course_assignment_faculty",
            "faculty_id",
            "unassigned_at"
        )
    )
