
from datetime import date, datetime, timezone
import csv
import io
import re
import secrets
import smtplib

from flask import (
    Blueprint, current_app, render_template, request,
    redirect, url_for, flash, abort
)
from flask_login import login_required, current_user
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from extensions import db
from models.assessment import Assessment
from models.attendance import Attendance
from models.course import Course
from models.enrollment import Enrollment
from models.faculty import Faculty
from models.faculty_course_assignment import FacultyCourseAssignment
from models.marks import Mark
from models.student import Student
from models.user import User
from models.academic_period import AcademicPeriod
from models.academic_setting import AcademicSetting
from models.academic_alert import AcademicAlert
from models.attendance_adjustment import AttendanceAdjustment
from models.audit_log import AuditLog
from models.prediction import ModelVersion, PredictionHistory
from services.accounts import (
    create_password_reset_token,
    email_delivery_configured,
    send_password_reset_email
)
from services.audit import record_audit
from services.attendance import review_adjustment
from services.alerts import record_support_action, scan_early_warnings
from services.policies import (
    DEFAULT_SETTINGS,
    get_policies
)
from services.academic_catalog import (
    DESIGNATIONS,
    FACULTY_SPECIALIZATIONS,
    QUALIFICATIONS
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")
MAX_STUDENT_CSV_BYTES = 2 * 1024 * 1024
STUDENT_CSV_COLUMNS = {
    "username",
    "email",
    "register_no",
    "full_name",
    "department",
    "semester"
}
STUDENT_GENDERS = ("Female", "Male", "Non-binary", "Prefer not to say")


def _student_metadata_form_values():
    phone_number = request.form.get("phone_number", "").strip()
    gender = request.form.get("gender", "").strip()
    date_of_birth_value = request.form.get("date_of_birth", "").strip()
    admission_year_value = request.form.get("admission_year", "").strip()
    academic_batch = request.form.get("academic_batch", "").strip()
    section = request.form.get("section", "").strip()
    try:
        date_of_birth = (
            date.fromisoformat(date_of_birth_value)
            if date_of_birth_value
            else None
        )
        admission_year = (
            int(admission_year_value)
            if admission_year_value
            else None
        )
    except ValueError:
        return None, "Enter a valid birth date and admission year."

    if (
        len(phone_number) > 20
        or gender not in {"", *STUDENT_GENDERS}
        or (date_of_birth and date_of_birth > date.today())
        or (
            admission_year is not None
            and not 1900 <= admission_year <= date.today().year + 1
        )
        or len(academic_batch) > 30
        or len(section) > 10
    ):
        return None, "Enter valid student profile details."

    return {
        "phone_number": phone_number or None,
        "gender": gender or None,
        "date_of_birth": date_of_birth,
        "admission_year": admission_year,
        "academic_batch": academic_batch or None,
        "section": section or None
    }, None


def _send_activation_email(user):
    lifetime = current_app.config["PASSWORD_RESET_TOKEN_TTL_MINUTES"]
    token, token_record = create_password_reset_token(user, lifetime)
    db.session.add(token_record)
    activation_url = (
        current_app.config["PUBLIC_BASE_URL"]
        + url_for("auth.reset_password", token=token)
    )
    try:
        sent = send_password_reset_email(
            current_app,
            user.email,
            activation_url,
            lifetime
        )
        if not sent:
            raise RuntimeError("Account activation email is not configured.")
        record_audit("activation_email_sent", "user", user.id)
        db.session.commit()
        return True
    except (OSError, smtplib.SMTPException):
        db.session.rollback()
        current_app.logger.exception("Account activation email delivery failed.")
        return False


@admin_bp.before_request
@login_required
def restrict_admin():
    if current_user.role != "admin":
        abort(403)


@admin_bp.route("/dashboard")
def dashboard():
    attendance_total = Attendance.query.count()
    attendance_present = Attendance.query.filter_by(status="present").count()
    overall_attendance = (
        round(attendance_present * 100 / attendance_total, 1)
        if attendance_total else None
    )

    average_score = db.session.query(
        func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
    ).select_from(Mark).join(
        Assessment, Mark.assessment_id == Assessment.id
    ).filter(
        Assessment.max_marks > 0
    ).scalar()
    average_score = round(float(average_score), 1) if average_score is not None else None

    course_scores = db.session.query(
        Course.course_name,
        func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
    ).join(
        Assessment, Assessment.course_id == Course.id
    ).join(
        Mark, Mark.assessment_id == Assessment.id
    ).filter(
        Assessment.max_marks > 0
    ).group_by(
        Course.id, Course.course_name
    ).order_by(
        Course.course_name
    ).limit(8).all()

    return render_template(
        "admin/dashboard.html",
        total_students=Student.query.count(),
        total_faculty=Faculty.query.count(),
        total_courses=Course.query.count(),
        overall_attendance=overall_attendance,
        average_score=average_score,
        course_labels=[row[0] for row in course_scores],
        course_scores=[round(float(row[1]), 1) for row in course_scores],
        recent_students=Student.query.order_by(Student.id.desc()).limit(5).all()
    )


@admin_bp.route("/academic-periods", methods=["GET", "POST"])
def academic_periods():
    if request.method == "POST":
        academic_year = request.form.get("academic_year", "").strip()
        try:
            semester = int(request.form.get("semester", ""))
            start_date = date.fromisoformat(request.form.get("start_date", ""))
            end_date = date.fromisoformat(request.form.get("end_date", ""))
        except ValueError:
            flash("Enter a valid semester and academic period dates.", "danger")
            return redirect(url_for("admin.academic_periods"))

        make_active = request.form.get("is_active") == "on"
        if (
            not re.fullmatch(r"[A-Za-z0-9-]{4,20}", academic_year)
            or semester < 1
            or semester > 8
            or end_date <= start_date
        ):
            flash("Enter a valid academic year, semester, and date range.", "danger")
            return redirect(url_for("admin.academic_periods"))
        period = AcademicPeriod(
            academic_year=academic_year,
            semester=semester,
            start_date=start_date,
            end_date=end_date,
            is_active=make_active
        )
        try:
            if make_active:
                AcademicPeriod.query.update(
                    {AcademicPeriod.is_active: False},
                    synchronize_session=False
                )
            db.session.add(period)
            db.session.flush()
            record_audit(
                "academic_period_created",
                "academic_period",
                period.id,
                {
                    "academic_year": period.academic_year,
                    "semester": period.semester,
                    "is_active": period.is_active
                }
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That academic year and semester already exist.", "warning")
            return redirect(url_for("admin.academic_periods"))
        flash("Academic period created.", "success")
        return redirect(url_for("admin.academic_periods"))

    periods = AcademicPeriod.query.order_by(
        AcademicPeriod.start_date.desc(),
        AcademicPeriod.semester
    ).all()
    return render_template("admin/academic_periods.html", periods=periods)


@admin_bp.route(
    "/academic-periods/<int:period_id>/activate",
    methods=["POST"]
)
def activate_academic_period(period_id):
    period = db.session.get(AcademicPeriod, period_id)
    if not period:
        abort(404)
    AcademicPeriod.query.update(
        {AcademicPeriod.is_active: False},
        synchronize_session=False
    )
    period.is_active = True
    record_audit(
        "academic_period_activated",
        "academic_period",
        period.id,
        {"academic_year": period.academic_year, "semester": period.semester}
    )
    db.session.commit()
    flash(
        f"{period.academic_year}, semester {period.semester} is now active.",
        "success"
    )
    return redirect(url_for("admin.academic_periods"))


@admin_bp.route("/model-comparison")
def model_comparison():
    model_versions = ModelVersion.query.order_by(
        ModelVersion.trained_at.desc()
    ).all()
    predictions = db.session.query(
        PredictionHistory,
        Student
    ).join(
        Student, PredictionHistory.student_id == Student.id
    ).order_by(
        PredictionHistory.predicted_at.desc()
    ).limit(100).all()
    return render_template(
        "admin/model_comparison.html",
        model_versions=model_versions,
        predictions=predictions
    )


@admin_bp.route("/models/train", methods=["POST"])
def train_models():
    from ml.training import train_and_compare

    try:
        results = train_and_compare(current_app.instance_path)
    except ValueError as error:
        flash(str(error), "warning")
        return redirect(url_for("admin.model_comparison"))
    record_audit(
        "academic_models_trained",
        "model_version",
        details={"model_count": len(results)}
    )
    db.session.commit()
    flash(
        "Model comparison completed. Best regression and risk models are active.",
        "success"
    )
    return redirect(url_for("admin.model_comparison"))


@admin_bp.route("/predictions/run", methods=["POST"])
def generate_predictions():
    from ml.predictions import run_predictions

    try:
        result = run_predictions(current_app.instance_path)
    except ValueError as error:
        flash(str(error), "warning")
        return redirect(url_for("admin.model_comparison"))
    record_audit(
        "academic_predictions_generated",
        "prediction_history",
        details=result
    )
    db.session.commit()
    flash(
        f"Created {result['created']} predictions and updated "
        f"{result['actuals_updated']} actual outcomes.",
        "success"
    )
    return redirect(url_for("admin.model_comparison"))


@admin_bp.route("/analytics/academic-risk")
def academic_risk_analytics():
    policies = get_policies()
    risk_cutoff = policies["academic_risk_thresholds"]["at_risk_below"]
    score_rows = db.session.query(
        Course.id,
        Mark.student_id,
        func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
    ).join(
        Assessment, Assessment.course_id == Course.id
    ).join(
        Mark, Mark.assessment_id == Assessment.id
    ).filter(
        Assessment.max_marks > 0
    ).group_by(
        Course.id, Mark.student_id
    ).all()
    by_course = {}
    for course_id, student_id, average in score_rows:
        stats = by_course.setdefault(course_id, {
            "students_with_marks": 0,
            "at_risk_students": 0,
            "score_total": 0.0
        })
        score = float(average)
        stats["students_with_marks"] += 1
        stats["at_risk_students"] += int(score < risk_cutoff)
        stats["score_total"] += score

    heatmap = []
    for course in Course.query.order_by(Course.semester, Course.course_name).all():
        stats = by_course.get(course.id)
        students_with_marks = stats["students_with_marks"] if stats else 0
        at_risk_students = stats["at_risk_students"] if stats else 0
        risk_rate = (
            round(at_risk_students * 100 / students_with_marks, 1)
            if students_with_marks else None
        )
        heatmap.append({
            "course": course,
            "students_with_marks": students_with_marks,
            "at_risk_students": at_risk_students,
            "risk_rate": risk_rate,
            "average_score": (
                round(stats["score_total"] / students_with_marks, 1)
                if students_with_marks else None
            )
        })
    return render_template(
        "admin/academic_risk_analytics.html",
        heatmap=heatmap,
        risk_cutoff=risk_cutoff
    )


@admin_bp.route("/audit-logs")
def audit_logs():
    page = AuditLog.query.outerjoin(
        User,
        AuditLog.actor_user_id == User.id
    ).order_by(
        AuditLog.created_at.desc()
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=50,
        error_out=False
    )
    return render_template("admin/audit_logs.html", audit_page=page)


@admin_bp.route("/students")
def students():
    search = request.args.get("search", "").strip()
    semester_filter = request.args.get("semester", type=int)
    if semester_filter not in range(1, 9):
        semester_filter = None
    batch_filter = request.args.get("batch", "").strip()
    section_filter = request.args.get("section", "").strip()

    query = Student.query.join(User)

    if search:
        query = query.filter(
            or_(
                Student.full_name.ilike(f"%{search}%"),
                Student.register_no.ilike(f"%{search}%")
            )
        )
    if semester_filter is not None:
        query = query.filter(Student.semester == semester_filter)
    if batch_filter:
        query = query.filter(Student.academic_batch == batch_filter)
    if section_filter:
        query = query.filter(Student.section == section_filter)

    students_page = query.order_by(Student.id.desc()).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )

    return render_template(
        "admin/students.html",
        students=students_page.items,
        students_page=students_page,
        search=search,
        semester_filter=semester_filter,
        batch_filter=batch_filter,
        section_filter=section_filter,
        batches=[
            value for (value,) in db.session.query(
                Student.academic_batch
            ).filter(
                Student.academic_batch.isnot(None)
            ).distinct().order_by(Student.academic_batch).all()
        ],
        sections=[
            value for (value,) in db.session.query(
                Student.section
            ).filter(
                Student.section.isnot(None)
            ).distinct().order_by(Student.section).all()
        ]
    )


@admin_bp.route("/students/add", methods=["GET", "POST"])
def add_student():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        register_no = request.form.get("register_no", "").strip()
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()
        semester = request.form.get("semester", type=int)
        metadata, metadata_error = _student_metadata_form_values()

        if not all([
            username, email, register_no, full_name, department
        ]) or semester is None:
            flash("All fields are required.", "danger")
            return redirect(url_for("admin.add_student"))
        if metadata_error:
            flash(metadata_error, "danger")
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

        user = User(
            username=username,
            email=email,
            role="student",
            is_active=True,
            must_change_password=True
        )
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        try:
            db.session.flush()
            student = Student(
                user_id=user.id,
                register_no=register_no,
                full_name=full_name,
                email=email,
                department=department,
                semester=semester,
                **metadata
            )
            db.session.add(student)
            record_audit(
                "student_created",
                "student",
                details={"register_no": register_no}
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("A student account already uses one of those details.", "danger")
            return redirect(url_for("admin.add_student"))

        if email_delivery_configured(current_app):
            if _send_activation_email(user):
                flash("Student created and activation instructions emailed.", "success")
            else:
                flash(
                    "Student created, but activation email could not be sent. "
                    "Use the export-activation-codes command to provide a secure link.",
                    "warning"
                )
        else:
            flash(
                "Student created and is awaiting activation. Configure email or run "
                "the export-activation-codes command to provide a secure link.",
                "success"
            )
        return redirect(url_for("admin.students"))

    return render_template(
        "admin/add_student.html",
        student_genders=STUDENT_GENDERS
    )


@admin_bp.route("/students/import", methods=["GET", "POST"])
def import_students():
    if request.method == "POST":
        uploaded_file = request.files.get("file")
        if not uploaded_file or not uploaded_file.filename:
            flash("Choose a CSV file to upload.", "danger")
            return redirect(url_for("admin.import_students"))

        payload = uploaded_file.stream.read(MAX_STUDENT_CSV_BYTES + 1)
        if len(payload) > MAX_STUDENT_CSV_BYTES:
            flash("CSV file exceeds the 2 MB upload limit.", "danger")
            return redirect(url_for("admin.import_students"))
        try:
            text = payload.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text))
            headers = [header.strip() for header in (reader.fieldnames or [])]
            if (
                len(headers) != len(STUDENT_CSV_COLUMNS)
                or set(headers) != STUDENT_CSV_COLUMNS
            ):
                flash(
                    "CSV headers must be username,email,register_no,full_name,"
                    "department,semester.",
                    "danger"
                )
                return redirect(url_for("admin.import_students"))
            reader.fieldnames = headers
            rows = list(reader)
        except (UnicodeDecodeError, csv.Error):
            flash("CSV must be a valid UTF-8 comma-separated file.", "danger")
            return redirect(url_for("admin.import_students"))

        if not rows or len(rows) > 1000:
            flash("Upload between 1 and 1,000 student rows.", "danger")
            return redirect(url_for("admin.import_students"))

        valid_rows = []
        errors = []
        seen_usernames = set()
        seen_emails = set()
        seen_register_numbers = set()
        email_pattern = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
        username_pattern = re.compile(r"^[A-Za-z0-9._-]{3,100}$")
        for line_number, row in enumerate(rows, start=2):
            values = {
                column: (row.get(column) or "").strip()
                for column in STUDENT_CSV_COLUMNS
            }
            if None in row:
                errors.append(f"row {line_number}: unexpected extra column")
                continue
            try:
                semester = int(values["semester"])
            except ValueError:
                errors.append(f"row {line_number}: semester must be a whole number")
                continue

            if (
                not username_pattern.fullmatch(values["username"])
                or not email_pattern.fullmatch(values["email"])
                or len(values["email"]) > 150
                or not values["register_no"]
                or len(values["register_no"]) > 30
                or not values["full_name"]
                or len(values["full_name"]) > 120
                or not values["department"]
                or len(values["department"]) > 100
                or semester < 1
                or semester > 12
            ):
                errors.append(f"row {line_number}: one or more fields are invalid")
                continue

            normalized = (
                values["username"].casefold(),
                values["email"].casefold(),
                values["register_no"].casefold()
            )
            if (
                normalized[0] in seen_usernames
                or normalized[1] in seen_emails
                or normalized[2] in seen_register_numbers
            ):
                errors.append(f"row {line_number}: duplicate value in CSV")
                continue
            seen_usernames.add(normalized[0])
            seen_emails.add(normalized[1])
            seen_register_numbers.add(normalized[2])
            values["semester"] = semester
            values["email"] = values["email"].lower()
            valid_rows.append(values)

        if errors:
            preview = "; ".join(errors[:10])
            if len(errors) > 10:
                preview += f"; and {len(errors) - 10} more error(s)"
            flash(f"CSV was not imported: {preview}.", "danger")
            return redirect(url_for("admin.import_students"))

        usernames = [row["username"] for row in valid_rows]
        emails = [row["email"] for row in valid_rows]
        register_numbers = [row["register_no"] for row in valid_rows]
        duplicate_user = User.query.filter(or_(
            User.username.in_(usernames),
            User.email.in_(emails)
        )).first()
        duplicate_student = Student.query.filter(or_(
            Student.register_no.in_(register_numbers),
            Student.email.in_(emails)
        )).first()
        if duplicate_user or duplicate_student:
            flash(
                "CSV was not imported: a username, email, or register number "
                "already exists.",
                "danger"
            )
            return redirect(url_for("admin.import_students"))

        profiles = []
        for row in valid_rows:
            user = User(
                username=row["username"],
                email=row["email"],
                role="student",
                is_active=True,
                must_change_password=True
            )
            user.set_password(secrets.token_urlsafe(32))
            profiles.append(Student(
                user=user,
                register_no=row["register_no"],
                full_name=row["full_name"],
                email=row["email"],
                department=row["department"],
                semester=row["semester"]
            ))
        db.session.add_all(profiles)
        record_audit(
            "students_imported",
            "student",
            details={"count": len(profiles)}
        )
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash(
                "CSV import conflicted with existing account data; no rows were imported.",
                "danger"
            )
            return redirect(url_for("admin.import_students"))

        flash(
            f"Imported {len(profiles)} students. Accounts require one-time activation; "
            "no passwords were exported.",
            "success"
        )
        return redirect(url_for("admin.students"))

    return render_template("admin/import_students.html")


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
        metadata, metadata_error = _student_metadata_form_values()

        if metadata_error:
            flash(metadata_error, "danger")
            return redirect(url_for(
                "admin.edit_student", student_id=student.id
            ))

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
            for field, value in metadata.items():
                setattr(student, field, value)

            student.user.email = email

            record_audit(
                "student_updated",
                "student",
                student.id,
                {"register_no": student.register_no}
            )
            db.session.commit()

            flash("Student record updated successfully.", "success")
            return redirect(url_for("admin.students"))

        except IntegrityError:
            db.session.rollback()
            flash("Email already belongs to another account.", "danger")

    return render_template(
        "admin/edit_student.html",
        student=student,
        student_genders=STUDENT_GENDERS
    )


@admin_bp.route("/students/<int:student_id>/deactivate",
                methods=["POST"])
def deactivate_student(student_id):

    student = db.session.get(Student, student_id)

    if not student:
        abort(404)

    student.user.is_active = False
    record_audit(
        "student_deactivated",
        "student",
        student.id,
        {"register_no": student.register_no}
    )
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
        faculty_code = request.form.get("faculty_code", "").strip()
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()
        phone_number = request.form.get("phone_number", "").strip()
        designation = request.form.get("designation", "").strip()
        specialization = request.form.get("specialization", "").strip()
        qualification = request.form.get("qualification", "").strip()
        experience_years = request.form.get("experience_years", type=int)

        if not all([
            username, email, faculty_code, full_name, department
        ]):
            flash("All fields are required.", "danger")
            return redirect(url_for("admin.add_faculty"))
        if (
            len(phone_number) > 20
            or designation not in {"", *DESIGNATIONS}
            or specialization not in {"", *FACULTY_SPECIALIZATIONS}
            or qualification not in {"", *QUALIFICATIONS}
            or (
                experience_years is not None
                and not 0 <= experience_years <= 60
            )
        ):
            flash("Enter valid faculty profile details.", "danger")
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

        user = User(
            username=username,
            email=email,
            role="faculty",
            is_active=True,
            must_change_password=True
        )
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        try:
            db.session.flush()
            faculty = Faculty(
                user_id=user.id,
                faculty_code=faculty_code,
                full_name=full_name,
                email=email,
                department=department,
                phone_number=phone_number or None,
                designation=designation or None,
                specialization=specialization or None,
                qualification=qualification or None,
                experience_years=experience_years
            )
            db.session.add(faculty)
            record_audit(
                "faculty_created",
                "faculty",
                details={"faculty_code": faculty_code}
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("A faculty account already uses one of those details.", "danger")
            return redirect(url_for("admin.add_faculty"))

        if email_delivery_configured(current_app):
            if _send_activation_email(user):
                flash("Faculty account created and activation instructions emailed.", "success")
            else:
                flash(
                    "Faculty account created, but activation email could not be sent. "
                    "Use the export-activation-codes command to provide a secure link.",
                    "warning"
                )
        else:
            flash(
                "Faculty account created and is awaiting activation. Configure email or "
                "run the export-activation-codes command to provide a secure link.",
                "success"
            )
        return redirect(url_for("admin.faculty_list"))

    return render_template(
        "admin/add_faculty.html",
        designations=DESIGNATIONS,
        specializations=FACULTY_SPECIALIZATIONS,
        qualifications=QUALIFICATIONS
    )


@admin_bp.route("/courses")
def course_list():
    search = request.args.get("search", "").strip()
    query = Course.query.join(Faculty)
    if search:
        query = query.filter(or_(
            Course.course_code.ilike(f"%{search}%"),
            Course.course_name.ilike(f"%{search}%"),
            Faculty.full_name.ilike(f"%{search}%")
        ))
    courses = query.order_by(Course.semester, Course.course_code).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=20,
        error_out=False
    )
    return render_template(
        "admin/courses.html",
        courses=courses,
        search=search
    )


def _form_int_value(name, default):
    value = request.form.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _course_form_values(course=None):
    code = request.form.get("course_code", "").strip().upper()
    name = request.form.get("course_name", "").strip()
    faculty_id = request.form.get("faculty_id", type=int)
    semester = request.form.get("semester", type=int)
    department = request.form.get("department", "").strip()
    credits = request.form.get("credits", type=int)
    category = request.form.get("category", "").strip()
    course_type = request.form.get("course_type", "theory").strip()
    lecture_hours = _form_int_value("lecture_hours", 3)
    tutorial_hours = _form_int_value("tutorial_hours", 0)
    practical_hours = _form_int_value("practical_hours", 0)
    internal_max_marks = _form_int_value("internal_max_marks", 40)
    external_max_marks = _form_int_value("external_max_marks", 60)
    total_max_marks = _form_int_value("total_max_marks", 100)
    minimum_passing_marks = _form_int_value("minimum_passing_marks", 40)
    if (
        not re.fullmatch(r"[A-Z0-9-]{2,30}", code)
        or not name
        or len(name) > 150
        or not department
        or len(department) > 100
        or semester is None
        or semester < 1
        or semester > 8
        or credits is None
        or credits < 1
        or credits > 30
        or category not in {"core", "elective", "lab", "project"}
        or course_type not in {
            "theory",
            "practical",
            "laboratory",
            "project",
            "elective",
            "internship"
        }
        or any(
            value is None or value < 0 or value > 60
            for value in (lecture_hours, tutorial_hours, practical_hours)
        )
        or any(
            value is None or value < 0
            for value in (
                internal_max_marks,
                external_max_marks,
                minimum_passing_marks
            )
        )
        or total_max_marks is None
        or total_max_marks <= 0
        or internal_max_marks + external_max_marks != total_max_marks
        or minimum_passing_marks > total_max_marks
    ):
        return None, "Enter valid course details."

    faculty_profile = Faculty.query.join(User).filter(
        Faculty.id == faculty_id,
        User.is_active.is_(True)
    ).first()
    if not faculty_profile:
        return None, "Select an active faculty member."

    duplicate = Course.query.filter(
        Course.course_code == code,
        Course.id != (course.id if course else -1)
    ).first()
    if duplicate:
        return None, "Course code already exists."

    return {
        "course_code": code,
        "course_name": name,
        "faculty_id": faculty_id,
        "semester": semester,
        "department": department,
        "credits": credits,
        "category": category,
        "course_type": course_type,
        "lecture_hours": lecture_hours,
        "tutorial_hours": tutorial_hours,
        "practical_hours": practical_hours,
        "internal_max_marks": internal_max_marks,
        "external_max_marks": external_max_marks,
        "total_max_marks": total_max_marks,
        "minimum_passing_marks": minimum_passing_marks
    }, None


@admin_bp.route("/courses/add", methods=["GET", "POST"])
def add_course():
    faculty_members = Faculty.query.join(User).filter(
        User.is_active.is_(True)
    ).order_by(Faculty.full_name).all()
    if request.method == "POST":
        values, error = _course_form_values()
        if error:
            flash(error, "danger")
            return redirect(url_for("admin.add_course"))
        course = Course(**values, is_active=True)
        db.session.add(course)
        try:
            db.session.flush()
            db.session.add(FacultyCourseAssignment(
                course_id=course.id,
                faculty_id=course.faculty_id,
                assigned_by_id=current_user.id,
                reason="Initial course assignment."
            ))
            record_audit("course_created", "course", course.id)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Course code already exists.", "danger")
            return redirect(url_for("admin.add_course"))
        flash("Course created.", "success")
        return redirect(url_for("admin.course_list"))

    return render_template(
        "admin/course_form.html",
        course=None,
        faculty_members=faculty_members
    )


@admin_bp.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
def edit_course(course_id):
    course = db.session.get(Course, course_id)
    if not course:
        abort(404)
    faculty_members = Faculty.query.join(User).filter(
        User.is_active.is_(True)
    ).order_by(Faculty.full_name).all()
    if request.method == "POST":
        values, error = _course_form_values(course)
        if error:
            flash(error, "danger")
            return redirect(url_for("admin.edit_course", course_id=course.id))
        previous_faculty_id = course.faculty_id
        for field, value in values.items():
            setattr(course, field, value)
        if previous_faculty_id != course.faculty_id:
            assigned_at = datetime.now(timezone.utc).replace(tzinfo=None)
            current_assignments = FacultyCourseAssignment.query.filter_by(
                course_id=course.id,
                is_primary=True,
                unassigned_at=None
            ).all()
            for assignment in current_assignments:
                assignment.unassigned_at = assigned_at
            db.session.add(FacultyCourseAssignment(
                course_id=course.id,
                faculty_id=course.faculty_id,
                assigned_by_id=current_user.id,
                assigned_at=assigned_at,
                reason="Faculty assignment updated by an administrator."
            ))
        record_audit("course_updated", "course", course.id)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Course code already exists.", "danger")
            return redirect(url_for("admin.edit_course", course_id=course.id))
        flash("Course updated.", "success")
        return redirect(url_for("admin.course_list"))

    return render_template(
        "admin/course_form.html",
        course=course,
        faculty_members=faculty_members
    )


@admin_bp.route("/courses/<int:course_id>/deactivate", methods=["POST"])
def deactivate_course(course_id):
    course = db.session.get(Course, course_id)
    if not course:
        abort(404)
    course.is_active = False
    record_audit("course_deactivated", "course", course.id)
    db.session.commit()
    flash("Course deactivated; its academic history is preserved.", "success")
    return redirect(url_for("admin.course_list"))


@admin_bp.route("/courses/<int:course_id>/enrollments", methods=["GET", "POST"])
def manage_enrollments(course_id):
    course = db.session.get(Course, course_id)
    if not course:
        abort(404)

    if request.method == "POST":
        student_id = request.form.get("student_id", type=int)
        academic_year = request.form.get("academic_year", "").strip()
        if (
            not course.is_active
            or not student_id
            or not re.fullmatch(r"[A-Za-z0-9-]{4,20}", academic_year)
        ):
            flash("Select a student and enter a valid academic year.", "danger")
            return redirect(url_for(
                "admin.manage_enrollments",
                course_id=course.id
            ))
        student = Student.query.join(User).filter(
            Student.id == student_id,
            User.is_active.is_(True)
        ).first()
        if not student:
            flash("Select an active student.", "danger")
            return redirect(url_for(
                "admin.manage_enrollments",
                course_id=course.id
            ))
        enrollment = Enrollment.query.filter_by(
            student_id=student.id,
            course_id=course.id,
            academic_year=academic_year
        ).first()
        if enrollment:
            flash("That student is already enrolled for this course and year.", "warning")
            return redirect(url_for(
                "admin.manage_enrollments",
                course_id=course.id
            ))
        enrollment = Enrollment(
            student_id=student.id,
            course_id=course.id,
            academic_year=academic_year
        )
        db.session.add(enrollment)
        try:
            db.session.flush()
            record_audit(
                "student_enrolled",
                "enrollment",
                enrollment.id,
                {"course_id": course.id, "student_id": student.id}
            )
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Enrollment already exists.", "warning")
            return redirect(url_for(
                "admin.manage_enrollments",
                course_id=course.id
            ))
        flash("Student enrolled.", "success")
        return redirect(url_for(
            "admin.manage_enrollments",
            course_id=course.id
        ))

    enrollments = Enrollment.query.filter_by(course_id=course.id).join(
        Student
    ).order_by(
        Enrollment.academic_year.desc(),
        Student.full_name
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )
    students = Student.query.join(User).filter(
        User.is_active.is_(True)
    ).order_by(Student.full_name).all()
    academic_years = [
        period.academic_year
        for period in AcademicPeriod.query.order_by(
            AcademicPeriod.start_date.desc()
        ).all()
    ]
    return render_template(
        "admin/enrollments.html",
        course=course,
        enrollments=enrollments,
        students=students,
        academic_years=list(dict.fromkeys(academic_years))
    )


@admin_bp.route("/enrollments/<int:enrollment_id>/remove", methods=["POST"])
def remove_enrollment(enrollment_id):
    enrollment = db.session.get(Enrollment, enrollment_id)
    if not enrollment:
        abort(404)
    has_attendance = Attendance.query.filter_by(
        student_id=enrollment.student_id,
        course_id=enrollment.course_id
    ).first()
    has_marks = Mark.query.join(Assessment).filter(
        Mark.student_id == enrollment.student_id,
        Assessment.course_id == enrollment.course_id
    ).first()
    if has_attendance or has_marks:
        flash(
            "Enrollment has academic records and cannot be removed. "
            "Deactivate the related account or course instead.",
            "warning"
        )
        return redirect(url_for(
            "admin.manage_enrollments",
            course_id=enrollment.course_id
        ))

    course_id = enrollment.course_id
    record_audit("enrollment_removed", "enrollment", enrollment.id)
    db.session.delete(enrollment)
    db.session.commit()
    flash("Enrollment removed.", "success")
    return redirect(url_for(
        "admin.manage_enrollments",
        course_id=course_id
    ))


@admin_bp.route("/settings/academic", methods=["GET", "POST"])
def academic_settings():
    policies = get_policies()
    if request.method == "POST":
        fields = (
            "performance_excellent_min",
            "performance_good_min",
            "performance_average_min",
            "risk_at_risk_below",
            "risk_needs_attention_below",
            "attendance_excellent_min",
            "attendance_good_min",
            "attendance_minimum_percent",
            "attendance_critical_min",
            "checkpoint_1",
            "checkpoint_2",
            "checkpoint_3"
        )
        values = {}
        try:
            values = {
                field: int(request.form.get(field, ""))
                for field in fields
            }
        except ValueError:
            flash("All thresholds and checkpoints must be whole numbers.", "danger")
            return redirect(url_for("admin.academic_settings"))

        bounded = all(0 <= value <= 100 for value in values.values())
        valid = (
            bounded
            and values["performance_excellent_min"]
            > values["performance_good_min"]
            > values["performance_average_min"]
            and values["risk_at_risk_below"]
            < values["risk_needs_attention_below"]
            and values["attendance_excellent_min"]
            > values["attendance_good_min"]
            > values["attendance_minimum_percent"]
            > values["attendance_critical_min"]
            and 1 <= values["checkpoint_1"] <= 33
            and 34 <= values["checkpoint_2"] <= 66
            and 67 <= values["checkpoint_3"] <= 99
        )
        if not valid:
            flash(
                "Thresholds must be between 0 and 100 and in descending category order; "
                "checkpoints must be three increasing values from 1 to 99.",
                "danger"
            )
            return redirect(url_for("admin.academic_settings"))

        updated_settings = {
            "performance_thresholds": {
                "excellent_min": values["performance_excellent_min"],
                "good_min": values["performance_good_min"],
                "average_min": values["performance_average_min"]
            },
            "academic_risk_thresholds": {
                "at_risk_below": values["risk_at_risk_below"],
                "needs_attention_below": values["risk_needs_attention_below"]
            },
            "attendance_policy": {
                "minimum_percent": values["attendance_minimum_percent"],
                "categories": {
                    "excellent_min": values["attendance_excellent_min"],
                    "good_min": values["attendance_good_min"],
                    "eligible_min": values["attendance_minimum_percent"],
                    "critical_min": values["attendance_critical_min"]
                },
                "allow_exemptions": "allow_exemptions" in request.form,
                "allow_condonation": "allow_condonation" in request.form
            },
            "prediction_checkpoints": [
                values["checkpoint_1"],
                values["checkpoint_2"],
                values["checkpoint_3"]
            ]
        }
        records = {
            setting.key: setting
            for setting in AcademicSetting.query.filter(
                AcademicSetting.key.in_(DEFAULT_SETTINGS.keys())
            ).all()
        }
        for key, value in updated_settings.items():
            record = records.get(key)
            if record:
                record.value = value
            else:
                db.session.add(AcademicSetting(
                    key=key,
                    value=value,
                    updated_by_id=current_user.id
                ))
            if record:
                record.updated_by_id = current_user.id
        record_audit(
            "academic_settings_updated",
            "academic_setting",
            details={"keys": sorted(updated_settings)}
        )
        db.session.commit()
        flash("Academic thresholds and checkpoints updated.", "success")
        return redirect(url_for("admin.academic_settings"))

    return render_template("admin/academic_settings.html", policies=policies)


@admin_bp.route("/attendance-adjustments")
def attendance_adjustment_list():
    status = request.args.get("status", "pending")
    if status not in {"pending", "approved", "rejected", "all"}:
        status = "pending"
    query = AttendanceAdjustment.query
    if status != "all":
        query = query.filter_by(status=status)
    adjustments = query.order_by(
        AttendanceAdjustment.created_at.desc()
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )
    return render_template(
        "admin/attendance_adjustments.html",
        adjustments=adjustments,
        status=status
    )


@admin_bp.route(
    "/attendance-adjustments/<int:adjustment_id>/review",
    methods=["POST"]
)
def review_attendance_adjustment(adjustment_id):
    adjustment = db.session.get(AttendanceAdjustment, adjustment_id)
    if not adjustment:
        abort(404)
    error = review_adjustment(
        adjustment,
        request.form.get("decision", ""),
        current_user
    )
    if error:
        flash(error, "warning")
        return redirect(url_for("admin.attendance_adjustment_list"))
    db.session.commit()
    flash("Attendance adjustment reviewed.", "success")
    return redirect(url_for("admin.attendance_adjustment_list"))


@admin_bp.route("/early-warnings")
def early_warnings():
    status = request.args.get("status", "open")
    if status not in {"open", "resolved", "all"}:
        status = "open"
    query = AcademicAlert.query.filter_by(category="early_warning")
    if status == "open":
        query = query.filter(
            AcademicAlert.status.in_(["new", "reviewed", "support_initiated"])
        )
    elif status == "resolved":
        query = query.filter_by(status="resolved")
    alerts = query.order_by(
        AcademicAlert.created_at.desc()
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )
    return render_template("admin/early_warnings.html", alerts=alerts, status=status)


@admin_bp.route("/early-warnings/run", methods=["POST"])
def run_early_warnings():
    summary = scan_early_warnings()
    record_audit("early_warning_scan", "academic_alert", details=summary)
    db.session.commit()
    flash(
        f"Early-warning scan complete: {summary['created']} new, "
        f"{summary['updated']} updated, {summary['flagged']} student(s) flagged.",
        "success"
    )
    return redirect(url_for("admin.early_warnings"))


@admin_bp.route(
    "/early-warnings/<int:alert_id>/support",
    methods=["POST"]
)
def create_support_action(alert_id):
    alert = db.session.get(AcademicAlert, alert_id)
    if not alert:
        abort(404)
    if alert.status == "resolved":
        flash("Resolved alerts cannot receive new support actions.", "warning")
        return redirect(url_for("admin.early_warnings"))
    action_type = request.form.get("action_type", "").strip()
    notes = request.form.get("notes", "").strip()
    raw_follow_up = request.form.get("follow_up_date", "").strip()
    if action_type not in {
        "mentoring",
        "academic_counseling",
        "attendance_followup",
        "parent_meeting"
    } or not 10 <= len(notes) <= 2000:
        flash("Select a support type and enter notes between 10 and 2,000 characters.", "danger")
        return redirect(url_for("admin.early_warnings"))
    try:
        follow_up_date = date.fromisoformat(raw_follow_up) if raw_follow_up else None
    except ValueError:
        flash("Enter a valid follow-up date.", "danger")
        return redirect(url_for("admin.early_warnings"))
    if follow_up_date and follow_up_date < date.today():
        flash("Follow-up date cannot be in the past.", "danger")
        return redirect(url_for("admin.early_warnings"))

    record_support_action(
        alert,
        current_user,
        action_type,
        notes,
        follow_up_date
    )
    record_audit(
        "student_support_action_created",
        "academic_alert",
        alert.id,
        {"action_type": action_type}
    )
    db.session.commit()
    flash("Support action recorded.", "success")
    return redirect(url_for("admin.early_warnings"))


@admin_bp.route("/early-warnings/<int:alert_id>/resolve", methods=["POST"])
def resolve_early_warning(alert_id):
    alert = db.session.get(AcademicAlert, alert_id)
    if not alert:
        abort(404)
    alert.status = "resolved"
    record_audit("early_warning_resolved", "academic_alert", alert.id)
    db.session.commit()
    flash("Early warning resolved.", "success")
    return redirect(url_for("admin.early_warnings"))
