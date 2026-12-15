
from flask import Blueprint, render_template, abort
from flask_login import login_required, current_user

from models.faculty import Faculty

faculty_bp = Blueprint("faculty", __name__, url_prefix="/faculty")


@faculty_bp.before_request
@login_required
def restrict_faculty():
    if current_user.role != "faculty":
        abort(403)


@faculty_bp.route("/dashboard")
def dashboard():

    faculty_profile = Faculty.query.filter_by(
        user_id=current_user.id
    ).first()

    return render_template(
        "faculty/dashboard.html",
        faculty=faculty_profile
    )
