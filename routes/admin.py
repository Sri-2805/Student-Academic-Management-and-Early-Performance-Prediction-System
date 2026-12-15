
from flask import (
    Blueprint, render_template, request,
    redirect, url_for, flash, abort
)
from flask_login import login_required, current_user
from sqlalchemy import or_
from werkzeug.security import generate_password_hash
from extensions import db
from models.user import User
from models.student import Student
from models.faculty import Faculty
from models.course import Course

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.before_request
@login_required
def restrict_admin():
    if current_user.role != "admin":
        abort(403)


@admin_bp.route("/dashboard")
def dashboard():
    return render_template(
        "admin/dashboard.html",
        total_students=Student.query.count(),
        total_faculty=Faculty.query.count(),
        total_courses=Course.query.count()
    )


@admin_bp.route("/students")
def students():
    search = request.args.get("search", "").strip()

    query = Student.query.join(User)

    if search:
        query = query.filter(
            or_(
                Student.full_name.ilike(f"%{search}%"),
                Student.register_no.ilike(f"%{search}%")
            )
        )

    students_list = query.order_by(Student.id.desc()).all()

    return render_template(
        "admin/students.html",
        students=students_list,
        search=search
    )


@admin_bp.route("/students/add", methods=["GET", "POST"])
def add_student():

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        register_no = request.form.get("register_no", "").strip()
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()
        semester = request.form.get("semester", type=int)

        if not all([
            username, email, password, register_no,
            full_name, department, semester
        ]):
            flash("All fields are required.", "danger")
            return redirect(url_for("admin.add_student"))

        if len(password) < 12:
            flash("Password must contain at least 12 characters.", "danger")
            return redirect(url_for("admin.add_student"))

        if semester < 1 or semester > 12:
            flash("Invalid semester.", "danger")
            return redirect(url_for("admin.add_student"))

        if User.query.filter(
            or_(User.username == username, User.email == email)
        ).first():
            flash("Username or email already exists.", "danger")
            return redirect(url_for("admin.add_student"))

        if Student.query.filter(
            or_(
                Student.register_no == register_no,
                Student.email == email
            )
        ).first():
            flash("Student register number or email already exists.", "danger")
            return redirect(url_for("admin.add_student"))

        try:
            user = User(
                username=username,
                email=email,
                role="student",
                is_active=True
            )
            user.set_password(password)

            db.session.add(user)
            db.session.flush()

            student = Student(
                user_id=user.id,
                register_no=register_no,
                full_name=full_name,
                email=email,
                department=department,
                semester=semester
            )

            db.session.add(student)
            db.session.commit()

            flash("Student account created successfully!", "success")
            return redirect(url_for("admin.students"))

        except Exception:
            db.session.rollback()
            flash("Unable to create student account.", "danger")

    return render_template("admin/add_student.html")


@admin_bp.route("/students/<int:student_id>/edit",
                methods=["GET", "POST"])
def edit_student(student_id):

    student = db.session.get(Student, student_id)

    if not student:
        abort(404)

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        department = request.form.get("department", "").strip()
        semester = request.form.get("semester", type=int)

        if not all([full_name, email, department, semester]):
            flash("All fields are required.", "danger")
            return redirect(url_for(
                "admin.edit_student", student_id=student.id
            ))

        if semester < 1 or semester > 12:
            flash("Invalid semester.", "danger")
            return redirect(url_for(
                "admin.edit_student", student_id=student.id
            ))

        existing = User.query.filter(
            User.email == email,
            User.id != student.user_id
        ).first()

        if existing:
            flash("Email already belongs to another account.", "danger")
            return redirect(url_for(
                "admin.edit_student", student_id=student.id
            ))

        try:
            student.full_name = full_name
            student.email = email
            student.department = department
            student.semester = semester

            student.user.email = email

            db.session.commit()

            flash("Student record updated successfully.", "success")
            return redirect(url_for("admin.students"))

        except Exception:
            db.session.rollback()
            flash("Unable to update student record.", "danger")

    return render_template("admin/edit_student.html", student=student)


@admin_bp.route("/students/<int:student_id>/deactivate",
                methods=["POST"])
def deactivate_student(student_id):

    student = db.session.get(Student, student_id)

    if not student:
        abort(404)

    student.user.is_active = False
    db.session.commit()

    flash("Student account deactivated.", "success")
    return redirect(url_for("admin.students"))


@admin_bp.route("/faculty")
def faculty_list():
    faculty_members = Faculty.query.order_by(Faculty.id.desc()).all()

    return render_template(
        "admin/faculty.html",
        faculty_members=faculty_members
    )


@admin_bp.route("/faculty/add", methods=["GET", "POST"])
def add_faculty():

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        faculty_code = request.form.get("faculty_code", "").strip()
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()

        if not all([
            username, email, password,
            faculty_code, full_name, department
        ]):
            flash("All fields are required.", "danger")
            return redirect(url_for("admin.add_faculty"))

        if len(password) < 12:
            flash("Password must contain at least 12 characters.", "danger")
            return redirect(url_for("admin.add_faculty"))

        if User.query.filter(
            or_(User.username == username, User.email == email)
        ).first():
            flash("Username or email already exists.", "danger")
            return redirect(url_for("admin.add_faculty"))

        if Faculty.query.filter(
            or_(
                Faculty.faculty_code == faculty_code,
                Faculty.email == email
            )
        ).first():
            flash("Faculty code or email already exists.", "danger")
            return redirect(url_for("admin.add_faculty"))

        try:
            user = User(
                username=username,
                email=email,
                role="faculty",
                is_active=True
            )
            user.set_password(password)

            db.session.add(user)
            db.session.flush()

            faculty = Faculty(
                user_id=user.id,
                faculty_code=faculty_code,
                full_name=full_name,
                email=email,
                department=department
            )

            db.session.add(faculty)
            db.session.commit()

            flash("Faculty account created successfully!", "success")
            return redirect(url_for("admin.faculty_list"))

        except Exception:
            db.session.rollback()
            flash("Unable to create faculty account.", "danger")

    return render_template("admin/add_faculty.html")
