
from flask import Blueprint, render_template, abort
from flask_login import login_required, current_user

from models.student import Student

student_bp = Blueprint("student", __name__, url_prefix="/student")


@student_bp.before_request
@login_required
def restrict_student():
    if current_user.role != "student":
        abort(403)


@student_bp.route("/dashboard")
def dashboard():

    student_profile = Student.query.filter_by(
        user_id=current_user.id
    ).first()

    return render_template(
        "student/dashboard.html",
        student=student_profile
    )
