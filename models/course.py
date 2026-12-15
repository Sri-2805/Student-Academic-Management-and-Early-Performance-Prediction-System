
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

    faculty = db.relationship("Faculty", backref="courses")
