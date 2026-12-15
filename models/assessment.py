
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
    max_marks = db.Column(db.Numeric(7, 2), nullable=False)
    assessment_date = db.Column(db.Date, nullable=False)

    course = db.relationship("Course", backref="assessments")
