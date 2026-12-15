
from sqlalchemy import text

from extensions import db


class Course(db.Model):
    __tablename__ = "courses"

    id = db.Column(db.Integer, primary_key=True)
    course_code = db.Column(db.String(30), unique=True, nullable=False)
    course_name = db.Column(db.String(150), nullable=False)

    faculty_id = db.Column(
        db.Integer,
        db.ForeignKey("faculty.id", ondelete="RESTRICT"),
        nullable=False
    )

    semester = db.Column(db.Integer, nullable=False)
    department = db.Column(db.String(100), nullable=False)
    credits = db.Column(
        db.Integer, default=3, server_default=text("3"), nullable=False
    )
    description = db.Column(db.Text)
    course_type = db.Column(
        db.String(20), default="theory", server_default=text("'theory'"), nullable=False
    )
    lecture_hours = db.Column(
        db.Integer, default=3, server_default=text("3"), nullable=False
    )
    tutorial_hours = db.Column(
        db.Integer, default=0, server_default=text("0"), nullable=False
    )
    practical_hours = db.Column(
        db.Integer, default=0, server_default=text("0"), nullable=False
    )
    internal_max_marks = db.Column(
        db.Numeric(5, 2), default=40, server_default=text("40"), nullable=False
    )
    external_max_marks = db.Column(
        db.Numeric(5, 2), default=60, server_default=text("60"), nullable=False
    )
    total_max_marks = db.Column(
        db.Numeric(5, 2), default=100, server_default=text("100"), nullable=False
    )
    minimum_passing_marks = db.Column(
        db.Numeric(5, 2), default=40, server_default=text("40"), nullable=False
    )
    category = db.Column(
        db.String(30), default="core", server_default=text("'core'"), nullable=False
    )
    is_active = db.Column(
        db.Boolean, default=True, server_default=text("1"), nullable=False
    )

    faculty = db.relationship("Faculty", backref="courses")
    faculty_assignments = db.relationship(
        "FacultyCourseAssignment",
        back_populates="course",
        order_by="FacultyCourseAssignment.assigned_at.desc()"
    )

    __table_args__ = (
        db.CheckConstraint("credits > 0", name="ck_course_credits_positive"),
        db.CheckConstraint(
            "course_type IN ('theory', 'practical', 'laboratory', 'project', "
            "'elective', 'internship')",
            name="ck_course_type"
        ),
        db.CheckConstraint(
            "lecture_hours >= 0 AND tutorial_hours >= 0 AND practical_hours >= 0",
            name="ck_course_hours_nonnegative"
        ),
        db.CheckConstraint(
            "internal_max_marks >= 0 AND external_max_marks >= 0 AND "
            "total_max_marks > 0 AND minimum_passing_marks >= 0 AND "
            "minimum_passing_marks <= total_max_marks AND "
            "internal_max_marks + external_max_marks = total_max_marks",
            name="ck_course_assessment_regulations"
        ),
        db.CheckConstraint(
            "category IN ('core', 'elective', 'lab', 'project')",
            name="ck_course_category"
        ),
    )
