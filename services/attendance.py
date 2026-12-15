from datetime import date, datetime, timezone

from extensions import db
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from services.audit import record_audit
from services.notifications import queue_notification


def adjusted_attendance_totals(records, adjustments):
    records = list(records)
    exempted_dates = set()
    condoned_dates = set()

    approved_adjustments = sorted(
        (
            adjustment for adjustment in adjustments
            if adjustment.status == "approved"
        ),
        key=lambda adjustment: (adjustment.start_date or date.min, adjustment.id or 0)
    )
    for adjustment in approved_adjustments:
        if not adjustment.start_date or not adjustment.end_date:
            continue
        eligible_absences = [
            record.attendance_date
            for record in records
            if record.status == "absent"
            and adjustment.start_date <= record.attendance_date <= adjustment.end_date
            and record.attendance_date not in exempted_dates
            and record.attendance_date not in condoned_dates
        ]
        adjusted_dates = eligible_absences[:adjustment.sessions]
        if adjustment.adjustment_type == "medical_exemption":
            exempted_dates.update(adjusted_dates)
        elif adjustment.adjustment_type == "condonation":
            condoned_dates.update(adjusted_dates)

    total_sessions = len(records) - len(exempted_dates)
    present_sessions = sum(record.status == "present" for record in records)
    present_sessions += len(condoned_dates)
    return present_sessions, total_sessions


def adjusted_attendance_percentage(records, adjustments):
    present_sessions, total_sessions = adjusted_attendance_totals(records, adjustments)
    if total_sessions <= 0:
        return None
    return round(present_sessions * 100.0 / total_sessions, 2)


def review_adjustment(adjustment, status, reviewer):
    if status not in {"approved", "rejected"}:
        return "Choose an approval or rejection decision."
    if adjustment.status != "pending":
        return "This adjustment has already been reviewed."
    if status == "approved":
        if not adjustment.start_date or not adjustment.end_date:
            return "The request has no valid date range and cannot be approved."
        absent_sessions = Attendance.query.filter(
            Attendance.student_id == adjustment.student_id,
            Attendance.course_id == adjustment.course_id,
            Attendance.status == "absent",
            Attendance.attendance_date >= adjustment.start_date,
            Attendance.attendance_date <= adjustment.end_date
        ).count()
        if absent_sessions < adjustment.sessions:
            return (
                "The requested sessions exceed recorded absences in the selected date range."
            )

    adjustment.status = status
    adjustment.reviewed_by_id = reviewer.id
    adjustment.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    queue_notification(
        adjustment.student.user,
        "attendance_adjustment",
        "Attendance request reviewed",
        f"Your {adjustment.adjustment_type.replace('_', ' ')} request for "
        f"{adjustment.course.course_name} was {status}.",
        adjustment.student.parent_email
    )
    record_audit(
        f"attendance_adjustment_{status}",
        "attendance_adjustment",
        adjustment.id,
        {"student_id": adjustment.student_id, "course_id": adjustment.course_id}
    )
    return None
