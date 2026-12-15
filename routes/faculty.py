
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for
)
from flask_login import login_required, current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from extensions import db
from models.academic_alert import AcademicAlert
from models.assessment import Assessment
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from models.course import Course
from models.enrollment import Enrollment
from models.faculty import Faculty
from models.marks import Mark
from models.student import Student
from services.audit import record_audit
from services.attendance import review_adjustment
from services.alerts import record_support_action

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

    courses = []
    student_count = 0
    attendance_rate = None
    average_score = None
    course_scores = []
    recent_results = []

    if faculty_profile:
        faculty_id = faculty_profile.id
        courses = Course.query.filter_by(
            faculty_id=faculty_id
        ).order_by(Course.course_name).all()

        student_count = db.session.query(
            func.count(func.distinct(Enrollment.student_id))
        ).join(
            Course, Course.id == Enrollment.course_id
        ).filter(
            Course.faculty_id == faculty_id
        ).scalar() or 0

        attendance_total = db.session.query(
            func.count(Attendance.id)
        ).join(
            Course, Course.id == Attendance.course_id
        ).filter(
            Course.faculty_id == faculty_id
        ).scalar() or 0
        attendance_present = db.session.query(
            func.count(Attendance.id)
        ).join(
            Course, Course.id == Attendance.course_id
        ).filter(
            Course.faculty_id == faculty_id,
            Attendance.status == "present"
        ).scalar() or 0
        if attendance_total:
            attendance_rate = round(attendance_present * 100 / attendance_total, 1)

        average_score = db.session.query(
            func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
        ).select_from(
            Mark
        ).join(
            Assessment, Mark.assessment_id == Assessment.id
        ).join(
            Course, Assessment.course_id == Course.id
        ).filter(
            Course.faculty_id == faculty_id,
            Assessment.max_marks > 0
        ).scalar()
        if average_score is not None:
            average_score = round(float(average_score), 1)

        course_scores = db.session.query(
            Course.course_name,
            func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
        ).join(
            Assessment, Assessment.course_id == Course.id
        ).join(
            Mark, Mark.assessment_id == Assessment.id
        ).filter(
            Course.faculty_id == faculty_id,
            Assessment.max_marks > 0
        ).group_by(
            Course.id, Course.course_name
        ).order_by(
            Course.course_name
        ).all()

        recent_results = db.session.query(
            Mark, Student, Assessment, Course
        ).join(
            Student, Mark.student_id == Student.id
        ).join(
            Assessment, Mark.assessment_id == Assessment.id
        ).join(
            Course, Assessment.course_id == Course.id
        ).filter(
            Course.faculty_id == faculty_id
        ).order_by(
            Assessment.assessment_date.desc(), Mark.id.desc()
        ).limit(5).all()

    return render_template(
        "faculty/dashboard.html",
        faculty=faculty_profile,
        courses=courses,
        student_count=student_count,
        attendance_rate=attendance_rate,
        average_score=average_score,
        course_labels=[row[0] for row in course_scores],
        course_scores=[round(float(row[1]), 1) for row in course_scores],
        recent_results=recent_results
    )


def _owned_course(course_id):
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    course = Course.query.filter_by(
        id=course_id,
        faculty_id=faculty_profile.id
    ).first()
    if not course:
        abort(404)
    return course


def _course_roster(course_id):
    return db.session.query(Student).join(
        Enrollment, Enrollment.student_id == Student.id
    ).filter(
        Enrollment.course_id == course_id
    ).distinct().order_by(
        Student.full_name,
        Student.id
    ).all()


@faculty_bp.route("/courses")
def course_list():
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    courses = []
    if faculty_profile:
        courses = Course.query.filter_by(
            faculty_id=faculty_profile.id
        ).order_by(Course.semester, Course.course_name).all()
    return render_template("faculty/courses.html", courses=courses)


@faculty_bp.route("/courses/<int:course_id>")
def course_detail(course_id):
    course = _owned_course(course_id)
    roster = _course_roster(course.id)
    assessments = Assessment.query.filter_by(
        course_id=course.id
    ).order_by(
        Assessment.assessment_date.desc(),
        Assessment.id.desc()
    ).all()
    return render_template(
        "faculty/course_detail.html",
        course=course,
        roster=roster,
        assessments=assessments
    )


@faculty_bp.route(
    "/courses/<int:course_id>/assessments/add",
    methods=["GET", "POST"]
)
def add_assessment(course_id):
    course = _owned_course(course_id)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        raw_max_marks = request.form.get("max_marks", "").strip()
        raw_date = request.form.get("assessment_date", "").strip()
        try:
            max_marks = Decimal(raw_max_marks)
            assessment_date = date.fromisoformat(raw_date)
        except (InvalidOperation, ValueError):
            flash("Enter a valid mark maximum and assessment date.", "danger")
            return redirect(url_for(
                "faculty.add_assessment",
                course_id=course.id
            ))

        if (
            not title
            or len(title) > 150
            or category not in {"quiz", "assignment", "midterm", "final", "internal"}
            or not max_marks.is_finite()
            or max_marks <= 0
            or max_marks > Decimal("99999.99")
        ):
            flash("Enter valid assessment details.", "danger")
            return redirect(url_for(
                "faculty.add_assessment",
                course_id=course.id
            ))
        if not course.is_active:
            flash("Assessments cannot be added to an inactive course.", "warning")
            return redirect(url_for(
                "faculty.course_detail",
                course_id=course.id
            ))

        assessment = Assessment(
            course_id=course.id,
            title=title,
            category=category,
            max_marks=max_marks,
            assessment_date=assessment_date
        )
        db.session.add(assessment)
        try:
            db.session.flush()
            record_audit("assessment_created", "assessment", assessment.id)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Assessment could not be saved because its data conflicts.", "danger")
            return redirect(url_for(
                "faculty.course_detail",
                course_id=course.id
            ))
        flash("Assessment created.", "success")
        return redirect(url_for(
            "faculty.course_detail",
            course_id=course.id
        ))

    return render_template("faculty/add_assessment.html", course=course)


@faculty_bp.route("/assessments/<int:assessment_id>/marks", methods=["GET", "POST"])
def assessment_marks(assessment_id):
    assessment = db.session.get(Assessment, assessment_id)
    if not assessment:
        abort(404)
    course = _owned_course(assessment.course_id)
    roster = _course_roster(course.id)
    roster_ids = [student.id for student in roster]
    existing_marks = {}
    if roster_ids:
        existing_marks = {
            mark.student_id: mark
            for mark in Mark.query.filter(
                Mark.assessment_id == assessment.id,
                Mark.student_id.in_(roster_ids)
            ).all()
        }

    if request.method == "POST":
        if not course.is_active:
            flash("Marks cannot be changed for an inactive course.", "warning")
            return redirect(url_for("faculty.course_detail", course_id=course.id))

        submitted_marks = {}
        for student in roster:
            raw_value = request.form.get(f"mark_{student.id}", "").strip()
            if not raw_value:
                continue
            try:
                value = Decimal(raw_value)
            except InvalidOperation:
                flash(f"Enter a valid mark for {student.full_name}.", "danger")
                return render_template(
                    "faculty/assessment_marks.html",
                    course=course,
                    assessment=assessment,
                    roster=roster,
                    existing_marks=existing_marks,
                    form_values=request.form
                )
            if (
                not value.is_finite()
                or value < 0
                or value > Decimal(assessment.max_marks)
            ):
                flash(
                    f"Marks for {student.full_name} must be between 0 and "
                    f"{assessment.max_marks}.",
                    "danger"
                )
                return render_template(
                    "faculty/assessment_marks.html",
                    course=course,
                    assessment=assessment,
                    roster=roster,
                    existing_marks=existing_marks,
                    form_values=request.form
                )
            submitted_marks[student.id] = value

        for student_id, value in submitted_marks.items():
            mark = existing_marks.get(student_id)
            if mark:
                mark.marks_obtained = value
            else:
                db.session.add(Mark(
                    student_id=student_id,
                    assessment_id=assessment.id,
                    marks_obtained=value
                ))
        record_audit(
            "assessment_marks_saved",
            "assessment",
            assessment.id,
            {"student_count": len(submitted_marks)}
        )
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Marks could not be saved because enrollment changed.", "danger")
            return redirect(url_for(
                "faculty.assessment_marks",
                assessment_id=assessment.id
            ))
        flash(f"Saved marks for {len(submitted_marks)} student(s).", "success")
        return redirect(url_for(
            "faculty.assessment_marks",
            assessment_id=assessment.id
        ))

    return render_template(
        "faculty/assessment_marks.html",
        course=course,
        assessment=assessment,
        roster=roster,
        existing_marks=existing_marks,
        form_values={}
    )


@faculty_bp.route("/courses/<int:course_id>/attendance", methods=["GET", "POST"])
def course_attendance(course_id):
    course = _owned_course(course_id)
    raw_date = request.values.get("attendance_date", date.today().isoformat())
    try:
        attendance_date = date.fromisoformat(raw_date)
    except ValueError:
        flash("Choose a valid attendance date.", "danger")
        return redirect(url_for("faculty.course_detail", course_id=course.id))

    if request.method == "POST":
        if not course.is_active:
            flash("Attendance cannot be changed for an inactive course.", "warning")
            return redirect(url_for("faculty.course_detail", course_id=course.id))
        if attendance_date > date.today():
            flash("Attendance cannot be recorded for a future date.", "danger")
            return redirect(url_for(
                "faculty.course_attendance",
                course_id=course.id,
                attendance_date=attendance_date.isoformat()
            ))

    roster = _course_roster(course.id)
    roster_ids = [student.id for student in roster]
    existing_attendance = {}
    if roster_ids:
        existing_attendance = {
            item.student_id: item
            for item in Attendance.query.filter(
                Attendance.course_id == course.id,
                Attendance.attendance_date == attendance_date,
                Attendance.student_id.in_(roster_ids)
            ).all()
        }

    if request.method == "POST":
        updates = {}
        for student in roster:
            status = request.form.get(f"attendance_{student.id}", "").strip()
            if not status:
                continue
            if status not in {"present", "absent"}:
                flash(f"Choose a valid status for {student.full_name}.", "danger")
                return render_template(
                    "faculty/course_attendance.html",
                    course=course,
                    roster=roster,
                    attendance_date=attendance_date,
                    today=date.today(),
                    existing_attendance=existing_attendance,
                    form_values=request.form
                )
            updates[student.id] = status

        for student_id, status in updates.items():
            item = existing_attendance.get(student_id)
            if item:
                item.status = status
            else:
                db.session.add(Attendance(
                    student_id=student_id,
                    course_id=course.id,
                    attendance_date=attendance_date,
                    status=status
                ))
        record_audit(
            "attendance_saved",
            "course",
            course.id,
            {
                "attendance_date": attendance_date.isoformat(),
                "student_count": len(updates)
            }
        )
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Attendance could not be saved because enrollment changed.", "danger")
            return redirect(url_for(
                "faculty.course_attendance",
                course_id=course.id,
                attendance_date=attendance_date.isoformat()
            ))
        flash(f"Saved attendance for {len(updates)} student(s).", "success")
        return redirect(url_for(
            "faculty.course_attendance",
            course_id=course.id,
            attendance_date=attendance_date.isoformat()
        ))

    return render_template(
        "faculty/course_attendance.html",
        course=course,
        roster=roster,
        attendance_date=attendance_date,
        today=date.today(),
        existing_attendance=existing_attendance,
        form_values={}
    )


@faculty_bp.route("/attendance-adjustments")
def attendance_adjustment_list():
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    status = request.args.get("status", "pending")
    if status not in {"pending", "approved", "rejected", "all"}:
        status = "pending"
    query = AttendanceAdjustment.query.join(
        Course, AttendanceAdjustment.course_id == Course.id
    ).filter(Course.faculty_id == faculty_profile.id)
    if status != "all":
        query = query.filter(AttendanceAdjustment.status == status)
    adjustments = query.order_by(
        AttendanceAdjustment.created_at.desc()
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )
    return render_template(
        "faculty/attendance_adjustments.html",
        adjustments=adjustments,
        status=status
    )


@faculty_bp.route(
    "/attendance-adjustments/<int:adjustment_id>/review",
    methods=["POST"]
)
def review_attendance_adjustment(adjustment_id):
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    adjustment = AttendanceAdjustment.query.join(
        Course, AttendanceAdjustment.course_id == Course.id
    ).filter(
        AttendanceAdjustment.id == adjustment_id,
        Course.faculty_id == faculty_profile.id
    ).first()
    if not adjustment:
        abort(404)
    error = review_adjustment(
        adjustment,
        request.form.get("decision", ""),
        current_user
    )
    if error:
        flash(error, "warning")
        return redirect(url_for("faculty.attendance_adjustment_list"))
    db.session.commit()
    flash("Attendance adjustment reviewed.", "success")
    return redirect(url_for("faculty.attendance_adjustment_list"))


@faculty_bp.route("/early-warnings")
def early_warnings():
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    alerts = AcademicAlert.query.filter_by(
        assigned_faculty_id=faculty_profile.id,
        category="early_warning"
    ).filter(
        AcademicAlert.status != "resolved"
    ).order_by(
        AcademicAlert.created_at.desc()
    ).paginate(
        page=max(1, request.args.get("page", 1, type=int)),
        per_page=25,
        error_out=False
    )
    return render_template("faculty/early_warnings.html", alerts=alerts)


@faculty_bp.route("/early-warnings/<int:alert_id>/support", methods=["POST"])
def create_support_action(alert_id):
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    alert = AcademicAlert.query.filter_by(
        id=alert_id,
        assigned_faculty_id=faculty_profile.id,
        category="early_warning"
    ).first()
    if not alert:
        abort(404)
    if alert.status == "resolved":
        flash("Resolved alerts cannot receive new support actions.", "warning")
        return redirect(url_for("faculty.early_warnings"))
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
        return redirect(url_for("faculty.early_warnings"))
    try:
        follow_up_date = date.fromisoformat(raw_follow_up) if raw_follow_up else None
    except ValueError:
        flash("Enter a valid follow-up date.", "danger")
        return redirect(url_for("faculty.early_warnings"))
    if follow_up_date and follow_up_date < date.today():
        flash("Follow-up date cannot be in the past.", "danger")
        return redirect(url_for("faculty.early_warnings"))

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
    return redirect(url_for("faculty.early_warnings"))


@faculty_bp.route("/early-warnings/<int:alert_id>/resolve", methods=["POST"])
def resolve_early_warning(alert_id):
    faculty_profile = Faculty.query.filter_by(user_id=current_user.id).first()
    if not faculty_profile:
        abort(404)
    alert = AcademicAlert.query.filter_by(
        id=alert_id,
        assigned_faculty_id=faculty_profile.id,
        category="early_warning"
    ).first()
    if not alert:
        abort(404)
    alert.status = "resolved"
    record_audit("early_warning_resolved", "academic_alert", alert.id)
    db.session.commit()
    flash("Early warning resolved.", "success")
    return redirect(url_for("faculty.early_warnings"))
