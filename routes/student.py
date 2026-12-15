
from collections import defaultdict
from datetime import date

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for
)
from flask_login import login_required, current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from extensions import db
from models.attendance_adjustment import AttendanceAdjustment
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.academic_alert import AcademicAlert
from models.assessment import Assessment
from models.attendance import Attendance
from models.course import Course
from models.enrollment import Enrollment
from models.marks import Mark
from models.prediction import PredictionHistory
from models.student import Student
from services.audit import record_audit
from services.notifications import queue_notification
from services.attendance import adjusted_attendance_totals
from services.policies import classify_attendance, get_policies
from services.reports import build_student_academic_report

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

    courses = []
    attendance_rate = None
    attendance_category = None
    average_score = None
    course_scores = []
    recent_results = []
    alerts = []
    predictions = []
    timeline_labels = []
    timeline_values = []
    course_analysis = []

    if student_profile:
        student_id = student_profile.id
        courses = db.session.query(
            Course
        ).join(
            Enrollment, Enrollment.course_id == Course.id
        ).filter(
            Enrollment.student_id == student_id
        ).order_by(
            Course.course_name
        ).all()

        attendance_records = Attendance.query.filter_by(
            student_id=student_id
        ).all()
        approved_adjustments = AttendanceAdjustment.query.filter_by(
            student_id=student_id,
            status="approved"
        ).all()
        records_by_course = defaultdict(list)
        adjustments_by_course = defaultdict(list)
        for record in attendance_records:
            records_by_course[record.course_id].append(record)
        for adjustment in approved_adjustments:
            adjustments_by_course[adjustment.course_id].append(adjustment)
        present_total = 0
        session_total = 0
        attendance_by_course = {}
        for course_id, course_records in records_by_course.items():
            present, total = adjusted_attendance_totals(
                course_records,
                adjustments_by_course[course_id]
            )
            present_total += present
            session_total += total
            attendance_by_course[course_id] = (
                round(present * 100 / total, 1) if total else None
            )
        if session_total:
            attendance_rate = round(present_total * 100 / session_total, 1)
            attendance_category = classify_attendance(
                attendance_rate,
                get_policies()["attendance_policy"]
            )

        average_score = db.session.query(
            func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
        ).select_from(
            Mark
        ).join(
            Assessment, Mark.assessment_id == Assessment.id
        ).filter(
            Mark.student_id == student_id,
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
            Mark.student_id == student_id,
            Assessment.max_marks > 0
        ).group_by(
            Course.id, Course.course_name
        ).order_by(
            Course.course_name
        ).all()
        scores_by_course = {
            row[0]: round(float(row[1]), 1) for row in course_scores
        }
        course_analysis = [
            {
                "course": course,
                "attendance": attendance_by_course.get(course.id),
                "average_score": scores_by_course.get(course.course_name)
            }
            for course in courses
        ]
        semester_results = db.session.query(
            StudentSemesterResult,
            AcademicPeriod
        ).join(
            AcademicPeriod,
            AcademicPeriod.id == StudentSemesterResult.period_id
        ).filter(
            StudentSemesterResult.student_id == student_id
        ).order_by(
            AcademicPeriod.start_date
        ).all()
        timeline_labels = [
            f"{period.academic_year} · S{period.semester}"
            for _, period in semester_results
        ]
        timeline_values = [
            round(float(result.final_percentage), 1)
            for result, _ in semester_results
        ]

        recent_results = db.session.query(
            Mark, Assessment, Course
        ).join(
            Assessment, Mark.assessment_id == Assessment.id
        ).join(
            Course, Assessment.course_id == Course.id
        ).filter(
            Mark.student_id == student_id
        ).order_by(
            Assessment.assessment_date.desc(), Mark.id.desc()
        ).limit(5).all()
        alerts = AcademicAlert.query.filter(
            AcademicAlert.student_id == student_id,
            AcademicAlert.status != "resolved"
        ).order_by(
            AcademicAlert.created_at.desc()
        ).limit(5).all()
        predictions = PredictionHistory.query.filter_by(
            student_id=student_id
        ).order_by(
            PredictionHistory.predicted_at.desc()
        ).limit(5).all()

    return render_template(
        "student/dashboard.html",
        student=student_profile,
        courses=courses,
        attendance_rate=attendance_rate,
        attendance_category=attendance_category,
        average_score=average_score,
        course_labels=[row[0] for row in course_scores],
        course_scores=[round(float(row[1]), 1) for row in course_scores],
        course_analysis=course_analysis,
        timeline_labels=timeline_labels,
        timeline_values=timeline_values,
        recent_results=recent_results,
        alerts=alerts,
        predictions=predictions
    )


@student_bp.route("/report.pdf")
def academic_report():
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        abort(404)
    report = build_student_academic_report(student)
    response = send_file(
        report,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"academic-report-{student.register_no}.pdf"
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@student_bp.route("/attendance-adjustments", methods=["GET", "POST"])
def attendance_adjustments():
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        abort(404)
    policies = get_policies()
    courses = db.session.query(Course).join(
        Enrollment, Enrollment.course_id == Course.id
    ).filter(
        Enrollment.student_id == student.id,
        Course.is_active.is_(True)
    ).distinct().order_by(Course.course_name).all()

    if request.method == "POST":
        adjustment_type = request.form.get("adjustment_type", "").strip()
        course_id = request.form.get("course_id", type=int)
        reason = request.form.get("reason", "").strip()
        try:
            sessions = int(request.form.get("sessions", ""))
            start_date = date.fromisoformat(request.form.get("start_date", ""))
            end_date = date.fromisoformat(request.form.get("end_date", ""))
        except ValueError:
            flash("Enter a valid session count and date range.", "danger")
            return redirect(url_for("student.attendance_adjustments"))

        permission_key = (
            "allow_exemptions"
            if adjustment_type == "medical_exemption"
            else "allow_condonation"
        )
        if adjustment_type not in {"medical_exemption", "condonation"}:
            flash("Choose a valid attendance request type.", "danger")
            return redirect(url_for("student.attendance_adjustments"))
        if not policies["attendance_policy"][permission_key]:
            flash("This type of attendance adjustment is currently disabled.", "warning")
            return redirect(url_for("student.attendance_adjustments"))
        enrolled_course = db.session.query(Course).join(
            Enrollment, Enrollment.course_id == Course.id
        ).filter(
            Enrollment.student_id == student.id,
            Course.id == course_id,
            Course.is_active.is_(True)
        ).first()
        if not enrolled_course:
            flash("Select a course in which you are actively enrolled.", "danger")
            return redirect(url_for("student.attendance_adjustments"))
        if (
            sessions < 1
            or sessions > 30
            or not reason
            or len(reason) > 500
            or start_date > end_date
            or end_date > date.today()
            or (end_date - start_date).days > 180
        ):
            flash("Enter a valid reason, session count, and past date range.", "danger")
            return redirect(url_for("student.attendance_adjustments"))

        overlapping = AttendanceAdjustment.query.filter(
            AttendanceAdjustment.student_id == student.id,
            AttendanceAdjustment.course_id == enrolled_course.id,
            AttendanceAdjustment.status.in_(["pending", "approved"]),
            AttendanceAdjustment.start_date <= end_date,
            AttendanceAdjustment.end_date >= start_date
        ).first()
        if overlapping:
            flash("An existing pending or approved request overlaps those dates.", "warning")
            return redirect(url_for("student.attendance_adjustments"))

        adjustment = AttendanceAdjustment(
            student_id=student.id,
            course_id=enrolled_course.id,
            requested_by_id=current_user.id,
            adjustment_type=adjustment_type,
            reason=reason,
            sessions=sessions,
            start_date=start_date,
            end_date=end_date
        )
        db.session.add(adjustment)
        queue_notification(
            current_user,
            "attendance_adjustment",
            "Attendance request submitted",
            f"Your {adjustment_type.replace('_', ' ')} request for "
            f"{enrolled_course.course_name} is pending review."
        )
        record_audit(
            "attendance_adjustment_requested",
            "attendance_adjustment",
            details={"course_id": enrolled_course.id, "type": adjustment_type}
        )
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("The request could not be saved. Please try again.", "danger")
            return redirect(url_for("student.attendance_adjustments"))
        flash("Attendance adjustment request submitted for review.", "success")
        return redirect(url_for("student.attendance_adjustments"))

    adjustments = AttendanceAdjustment.query.filter_by(
        student_id=student.id
    ).order_by(
        AttendanceAdjustment.created_at.desc()
    ).limit(50).all()
    return render_template(
        "student/attendance_adjustments.html",
        student=student,
        courses=courses,
        adjustments=adjustments,
        attendance_policy=policies["attendance_policy"],
        today=date.today()
    )
