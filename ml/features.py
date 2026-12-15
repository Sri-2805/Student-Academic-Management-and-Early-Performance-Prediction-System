from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np

from extensions import db
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.assessment import Assessment
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from models.course import Course
from models.enrollment import Enrollment
from models.marks import Mark
from models.student import Student
from services.attendance import adjusted_attendance_totals
from services.policies import classify_academic_risk, get_policies


FEATURE_NAMES = [
    "checkpoint_percent",
    "semester_number",
    "enrolled_courses",
    "assessments_completed",
    "scheduled_assessments",
    "assessment_completion_ratio",
    "assessment_average",
    "failed_courses_to_date",
    "attendance_percentage",
    "attendance_sessions",
    "has_assessment_data",
    "has_attendance_data",
    "previous_final_percentage",
    "has_prior_result"
]


@dataclass
class FeatureDataset:
    features: np.ndarray
    final_percentages: np.ndarray
    risk_labels: np.ndarray
    pass_labels: np.ndarray
    student_ids: np.ndarray
    period_ids: np.ndarray
    checkpoints: np.ndarray
    snapshots: list


def _checkpoint_date(period, checkpoint_percent):
    duration = (period.end_date - period.start_date).days
    return period.start_date + timedelta(
        days=round(duration * checkpoint_percent / 100)
    )


def _as_cutoff_datetime(checkpoint_date):
    return datetime.combine(checkpoint_date, time.max)


def extract_feature_snapshot(student, period, checkpoint_percent, policies=None):
    if policies is None:
        policies = get_policies()
    if checkpoint_percent < 1 or checkpoint_percent > 99:
        raise ValueError("Prediction checkpoint must be from 1 through 99.")

    cutoff_date = _checkpoint_date(period, checkpoint_percent)
    cutoff_at = _as_cutoff_datetime(cutoff_date)
    enrollments = db.session.query(Enrollment, Course).join(
        Course, Enrollment.course_id == Course.id
    ).filter(
        Enrollment.student_id == student.id,
        Enrollment.academic_year == period.academic_year,
        Course.semester == period.semester,
        Enrollment.created_at <= cutoff_at
    ).all()
    course_ids = list({course.id for _, course in enrollments})

    scheduled_assessments = 0
    completed_assessments = 0
    scores_by_course = {}
    if course_ids:
        scheduled_assessments = Assessment.query.filter(
            Assessment.course_id.in_(course_ids),
            Assessment.created_at <= cutoff_at,
            Assessment.assessment_date >= period.start_date,
            Assessment.assessment_date <= cutoff_date
        ).count()
        mark_rows = db.session.query(Mark, Assessment).join(
            Assessment, Mark.assessment_id == Assessment.id
        ).filter(
            Mark.student_id == student.id,
            Assessment.course_id.in_(course_ids),
            Assessment.created_at <= cutoff_at,
            Assessment.assessment_date >= period.start_date,
            Assessment.assessment_date <= cutoff_date,
            Mark.recorded_at <= cutoff_at,
            Mark.updated_at <= cutoff_at,
            Assessment.max_marks > 0
        ).all()
        marks_by_assessment = {}
        for mark, assessment in mark_rows:
            percentage = (
                float(mark.marks_obtained) * 100.0 / float(assessment.max_marks)
            )
            marks_by_assessment[assessment.id] = percentage
            scores_by_course.setdefault(assessment.course_id, []).append(percentage)
        completed_assessments = len(marks_by_assessment)

    attendance_by_course = {}
    attendance_sessions = 0
    adjustments_by_course = {}
    if course_ids:
        attendance_records = Attendance.query.filter(
            Attendance.student_id == student.id,
            Attendance.course_id.in_(course_ids),
            Attendance.attendance_date >= period.start_date,
            Attendance.attendance_date <= cutoff_date,
            Attendance.created_at <= cutoff_at,
            Attendance.updated_at <= cutoff_at
        ).all()
        for record in attendance_records:
            attendance_by_course.setdefault(record.course_id, []).append(record)
        adjustments = AttendanceAdjustment.query.filter(
            AttendanceAdjustment.student_id == student.id,
            AttendanceAdjustment.course_id.in_(course_ids),
            AttendanceAdjustment.status == "approved",
            AttendanceAdjustment.reviewed_at <= cutoff_at,
            AttendanceAdjustment.start_date <= cutoff_date,
            AttendanceAdjustment.end_date >= period.start_date
        ).all()
        for adjustment in adjustments:
            adjustments_by_course.setdefault(adjustment.course_id, []).append(
                adjustment
            )

    present_sessions = 0
    total_sessions = 0
    for course_id, records in attendance_by_course.items():
        present, total = adjusted_attendance_totals(
            records,
            adjustments_by_course.get(course_id, [])
        )
        present_sessions += present
        total_sessions += total
    attendance_percentage = (
        present_sessions * 100.0 / total_sessions if total_sessions else 0.0
    )

    observed_scores = [
        score
        for course_scores in scores_by_course.values()
        for score in course_scores
    ]
    assessment_average = (
        sum(observed_scores) / len(observed_scores) if observed_scores else 0.0
    )
    at_risk_below = policies["academic_risk_thresholds"]["at_risk_below"]
    failed_courses_to_date = sum(
        sum(course_scores) / len(course_scores) < at_risk_below
        for course_scores in scores_by_course.values()
        if course_scores
    )
    prior_result = db.session.query(StudentSemesterResult).join(
        AcademicPeriod,
        StudentSemesterResult.period_id == AcademicPeriod.id
    ).filter(
        StudentSemesterResult.student_id == student.id,
        AcademicPeriod.end_date < period.start_date,
        StudentSemesterResult.updated_at <= cutoff_at
    ).order_by(
        AcademicPeriod.end_date.desc()
    ).first()

    snapshot = {
        "checkpoint_percent": int(checkpoint_percent),
        "semester_number": int(period.semester),
        "enrolled_courses": len(course_ids),
        "assessments_completed": completed_assessments,
        "scheduled_assessments": scheduled_assessments,
        "assessment_completion_ratio": (
            completed_assessments / scheduled_assessments
            if scheduled_assessments
            else 0.0
        ),
        "assessment_average": round(assessment_average, 4),
        "failed_courses_to_date": int(failed_courses_to_date),
        "attendance_percentage": round(attendance_percentage, 4),
        "attendance_sessions": total_sessions,
        "has_assessment_data": int(bool(observed_scores)),
        "has_attendance_data": int(total_sessions > 0),
        "previous_final_percentage": (
            float(prior_result.final_percentage) if prior_result else 0.0
        ),
        "has_prior_result": int(prior_result is not None)
    }
    return snapshot


def build_training_dataset(policies=None):
    if policies is None:
        policies = get_policies()
    completed_results = StudentSemesterResult.query.join(
        AcademicPeriod,
        StudentSemesterResult.period_id == AcademicPeriod.id
    ).filter(
        AcademicPeriod.end_date < date.today()
    ).order_by(
        AcademicPeriod.start_date,
        StudentSemesterResult.student_id
    ).all()

    features = []
    final_percentages = []
    risk_labels = []
    pass_labels = []
    student_ids = []
    period_ids = []
    checkpoints = []
    snapshots = []
    checkpoint_values = policies["prediction_checkpoints"]

    for result in completed_results:
        student = result.student
        period = result.period
        for checkpoint in checkpoint_values:
            snapshot = extract_feature_snapshot(
                student,
                period,
                checkpoint,
                policies
            )
            features.append([snapshot[name] for name in FEATURE_NAMES])
            final_percentage = float(result.final_percentage)
            risk_label = classify_academic_risk(
                final_percentage,
                result.failed_subjects,
                policies["academic_risk_thresholds"]
            )
            final_percentages.append(final_percentage)
            risk_labels.append(risk_label)
            pass_labels.append(int(risk_label != "At Risk"))
            student_ids.append(student.id)
            period_ids.append(period.id)
            checkpoints.append(checkpoint)
            snapshots.append(snapshot)

    if not features:
        raise ValueError(
            "No completed semester outcomes are available. Add historical "
            "StudentSemesterResult records before training."
        )

    return FeatureDataset(
        features=np.asarray(features, dtype=float),
        final_percentages=np.asarray(final_percentages, dtype=float),
        risk_labels=np.asarray(risk_labels, dtype=str),
        pass_labels=np.asarray(pass_labels, dtype=int),
        student_ids=np.asarray(student_ids, dtype=int),
        period_ids=np.asarray(period_ids, dtype=int),
        checkpoints=np.asarray(checkpoints, dtype=int),
        snapshots=snapshots
    )
