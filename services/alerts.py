from collections import defaultdict
from datetime import date

from extensions import db
from models.academic_alert import AcademicAlert
from models.academic_period import AcademicPeriod
from models.assessment import Assessment
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from models.course import Course
from models.enrollment import Enrollment
from models.marks import Mark
from models.student import Student
from models.user import User
from services.attendance import adjusted_attendance_totals
from services.notifications import queue_notification
from services.policies import get_policies


SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def _periods_by_semester():
    periods = AcademicPeriod.query.order_by(AcademicPeriod.start_date.desc()).all()
    latest = {}
    active = {}
    for period in periods:
        latest.setdefault(period.semester, period)
        if period.is_active:
            active.setdefault(period.semester, period)
    return active, latest


def scan_early_warnings():
    today = date.today()
    policies = get_policies()
    students = Student.query.join(User).filter(User.is_active.is_(True)).all()
    if not students:
        return {"created": 0, "updated": 0, "flagged": 0}

    student_ids = [student.id for student in students]
    active_periods, latest_periods = _periods_by_semester()
    enrollment_rows = db.session.query(Enrollment, Course).join(
        Course, Enrollment.course_id == Course.id
    ).filter(
        Enrollment.student_id.in_(student_ids),
        Course.is_active.is_(True)
    ).all()
    enrollments_by_student = defaultdict(list)
    for enrollment, course in enrollment_rows:
        enrollments_by_student[enrollment.student_id].append((enrollment, course))

    student_periods = {}
    course_ids_by_student = {}
    all_course_ids = set()
    for student in students:
        period = active_periods.get(student.semester) or latest_periods.get(
            student.semester
        )
        student_enrollments = [
            (enrollment, course)
            for enrollment, course in enrollments_by_student[student.id]
            if course.semester == student.semester
        ]
        if period:
            in_period = [
                (enrollment, course)
                for enrollment, course in student_enrollments
                if enrollment.academic_year == period.academic_year
            ]
            if in_period:
                student_enrollments = in_period
        if not student_enrollments:
            continue
        if not period or not any(
            enrollment.academic_year == period.academic_year
            for enrollment, _ in student_enrollments
        ):
            years = [enrollment.academic_year for enrollment, _ in student_enrollments]
            most_recent_year = max(years)
            student_enrollments = [
                (enrollment, course)
                for enrollment, course in student_enrollments
                if enrollment.academic_year == most_recent_year
            ]
            matching_period = AcademicPeriod.query.filter_by(
                academic_year=most_recent_year,
                semester=student.semester
            ).first()
            period = matching_period
        student_periods[student.id] = period
        course_ids = {course.id for _, course in student_enrollments}
        course_ids_by_student[student.id] = course_ids
        all_course_ids.update(course_ids)

    if not all_course_ids:
        return {"created": 0, "updated": 0, "flagged": 0}

    attendance_query = Attendance.query.filter(
        Attendance.student_id.in_(student_ids),
        Attendance.course_id.in_(all_course_ids),
        Attendance.attendance_date <= today
    )
    attendance_rows = attendance_query.all()
    adjustments = AttendanceAdjustment.query.filter(
        AttendanceAdjustment.student_id.in_(student_ids),
        AttendanceAdjustment.course_id.in_(all_course_ids),
        AttendanceAdjustment.status == "approved"
    ).all()
    attendance_by_student_course = defaultdict(list)
    for record in attendance_rows:
        period = student_periods.get(record.student_id)
        if period and not (period.start_date <= record.attendance_date <= min(
            period.end_date,
            today
        )):
            continue
        if record.course_id in course_ids_by_student.get(record.student_id, set()):
            attendance_by_student_course[
                (record.student_id, record.course_id)
            ].append(record)
    adjustments_by_student_course = defaultdict(list)
    for adjustment in adjustments:
        if adjustment.course_id in course_ids_by_student.get(
            adjustment.student_id,
            set()
        ):
            adjustments_by_student_course[
                (adjustment.student_id, adjustment.course_id)
            ].append(adjustment)

    mark_rows = db.session.query(Mark, Assessment, Course).join(
        Assessment, Mark.assessment_id == Assessment.id
    ).join(
        Course, Assessment.course_id == Course.id
    ).filter(
        Mark.student_id.in_(student_ids),
        Assessment.course_id.in_(all_course_ids),
        Assessment.assessment_date <= today,
        Assessment.max_marks > 0
    ).all()
    marks_by_student_course = defaultdict(list)
    for mark, assessment, course in mark_rows:
        period = student_periods.get(mark.student_id)
        if period and not (
            period.start_date <= assessment.assessment_date <= min(period.end_date, today)
        ):
            continue
        if course.id in course_ids_by_student.get(mark.student_id, set()):
            marks_by_student_course[
                (mark.student_id, course.id)
            ].append(
                float(mark.marks_obtained) * 100.0 / float(assessment.max_marks)
            )

    open_alerts = AcademicAlert.query.filter(
        AcademicAlert.category == "early_warning",
        AcademicAlert.status.in_(["new", "reviewed", "support_initiated"])
    ).all()
    existing_by_student_period = {}
    for alert in open_alerts:
        existing_by_student_period.setdefault(
            (alert.student_id, alert.period_id),
            alert
        )

    created = 0
    updated = 0
    flagged = 0
    for student in students:
        period = student_periods.get(student.id)
        course_ids = course_ids_by_student.get(student.id)
        if not course_ids:
            continue

        attendance_totals = []
        course_attendance_rates = {}
        for course_id in course_ids:
            records = attendance_by_student_course[
                (student.id, course_id)
            ]
            if not records:
                continue
            present, total = adjusted_attendance_totals(
                records,
                adjustments_by_student_course[(student.id, course_id)]
            )
            attendance_totals.append((present, total))
            if total:
                course_attendance_rates[course_id] = present * 100.0 / total
        total_present = sum(row[0] for row in attendance_totals)
        total_sessions = sum(row[1] for row in attendance_totals)
        attendance_percentage = (
            total_present * 100.0 / total_sessions if total_sessions else None
        )

        course_score_averages = {
            course_id: sum(scores) / len(scores)
            for course_id in course_ids
            if (scores := marks_by_student_course[(student.id, course_id)])
        }
        student_scores = [
            score
            for course_id in course_ids
            for score in marks_by_student_course[(student.id, course_id)]
        ]
        average_score = sum(student_scores) / len(student_scores) if student_scores else None
        risk_thresholds = policies["academic_risk_thresholds"]
        attendance_policy = policies["attendance_policy"]
        failed_courses = [
            course_id
            for course_id, score in course_score_averages.items()
            if score < risk_thresholds["at_risk_below"]
        ]
        reasons = []
        severity = "low"
        if average_score is not None and (
            average_score < risk_thresholds["needs_attention_below"] or failed_courses
        ):
            reasons.append("academic_performance_below_threshold")
            severity = "critical" if failed_courses or (
                average_score < risk_thresholds["at_risk_below"]
            ) else "high"
        if (
            attendance_percentage is not None
            and attendance_percentage < attendance_policy["minimum_percent"]
        ):
            reasons.append("attendance_below_minimum")
            attendance_severity = (
                "critical"
                if attendance_percentage
                < attendance_policy["categories"]["critical_min"]
                else "high"
            )
            if SEVERITY_ORDER[attendance_severity] > SEVERITY_ORDER[severity]:
                severity = attendance_severity
        key = (student.id, period.id if period else None)
        if not reasons:
            alert = existing_by_student_period.get(key)
            if alert and alert.status in {"new", "reviewed"}:
                alert.status = "resolved"
                alert.details = {
                    **alert.details,
                    "resolution_reason": (
                        "Latest recorded indicators meet configured thresholds."
                    )
                }
                queue_notification(
                    student.user,
                    "early_warning_resolved",
                    "Academic warning cleared",
                    "Your latest recorded academic indicators meet the configured "
                    "support thresholds.",
                    student.parent_email
                )
                updated += 1
            continue

        flagged += 1
        courses = {
            course.id: course
            for _, course in enrollments_by_student[student.id]
            if course.id in course_ids
        }
        priority_course_id = None
        if failed_courses:
            priority_course_id = min(
                failed_courses,
                key=lambda course_id: course_score_averages[course_id]
            )
        elif course_attendance_rates:
            priority_course_id = min(
                course_attendance_rates,
                key=course_attendance_rates.get
            )
        elif course_score_averages:
            priority_course_id = min(
                course_score_averages,
                key=course_score_averages.get
            )
        assigned_faculty_id = (
            courses[priority_course_id].faculty_id if priority_course_id else None
        )
        details = {
            "reasons": reasons,
            "average_assessment_percentage": (
                round(average_score, 2) if average_score is not None else None
            ),
            "attendance_percentage": (
                round(attendance_percentage, 2)
                if attendance_percentage is not None
                else None
            ),
            "failed_subject_count": len(failed_courses),
            "thresholds": {
                "needs_attention_below": risk_thresholds["needs_attention_below"],
                "attendance_minimum_percent": attendance_policy["minimum_percent"]
            }
        }
        alert = existing_by_student_period.get(key)
        if alert:
            severity_increased = (
                SEVERITY_ORDER[severity] > SEVERITY_ORDER[alert.severity]
            )
            alert.severity = severity
            alert.details = details
            alert.assigned_faculty_id = assigned_faculty_id
            alert.title = "Academic support recommended"
            updated += 1
            if severity_increased:
                queue_notification(
                    student.user,
                    "early_warning",
                    "Academic risk increased",
                    "Your latest academic records show indicators that may benefit "
                    "from faculty support.",
                    student.parent_email
                )
        else:
            alert = AcademicAlert(
                student_id=student.id,
                period_id=period.id if period else None,
                assigned_faculty_id=assigned_faculty_id,
                category="early_warning",
                severity=severity,
                status="new",
                title="Academic support recommended",
                details=details
            )
            db.session.add(alert)
            queue_notification(
                student.user,
                "early_warning",
                "Academic support recommended",
                "Your latest academic records show indicators that may benefit "
                "from faculty support.",
                student.parent_email
            )
            existing_by_student_period[key] = alert
            created += 1

    return {"created": created, "updated": updated, "flagged": flagged}


def record_support_action(alert, actor, action_type, notes, follow_up_date):
    from models.academic_alert import StudentSupportAction

    action = StudentSupportAction(
        student_id=alert.student_id,
        alert_id=alert.id,
        created_by_id=actor.id,
        action_type=action_type,
        notes=notes,
        follow_up_date=follow_up_date
    )
    db.session.add(action)
    alert.status = "support_initiated"
    queue_notification(
        alert.student.user,
        "support_action",
        "Faculty support recorded",
        f"Academic support has been recorded for {alert.title}.",
        alert.student.parent_email
    )
    return action
