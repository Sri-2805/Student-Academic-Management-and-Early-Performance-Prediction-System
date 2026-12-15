
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user
from models.user import User

auth_bp = Blueprint("auth", __name__)


# LOGIN FUNCTION
@auth_bp.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        user = User.query.filter_by(username=username).first()

        if user and user.is_active and user.check_password(password):
            login_user(user)
            flash("Login successful!", "success")
            return redirect(url_for("auth.dashboard"))

        flash("Invalid username or password.", "danger")

    return render_template("login.html")


# REPLACE YOUR OLD DASHBOARD FUNCTION WITH THIS
@auth_bp.route("/dashboard")
@login_required
@login_required
def dashboard():

    if current_user.role == "admin":
        return redirect(url_for("admin.dashboard"))

    elif current_user.role == "faculty":
        return redirect(url_for("faculty.dashboard"))

    elif current_user.role == "student":
        return redirect(url_for("student.dashboard"))

    logout_user()
    flash("Invalid account role.", "danger")
    return redirect(url_for("auth.login"))


# LOGOUT FUNCTION
@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():

    logout_user()
    flash("You have logged out successfully.", "success")

    return redirect(url_for("auth.login"))