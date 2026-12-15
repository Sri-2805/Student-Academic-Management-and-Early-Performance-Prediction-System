from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle
)
from sqlalchemy import func

from extensions import db
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.assessment import Assessment
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from models.course import Course
from models.enrollment import Enrollment
from models.marks import Mark
from models.prediction import PredictionHistory
from services.attendance import adjusted_attendance_totals


def build_student_academic_report(student):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        alignment=TA_CENTER,
        textColor=colors.HexColor("#172554"),
        spaceAfter=12
    )
    section_style = ParagraphStyle(
        "ReportSection",
        parent=styles["Heading2"],
        textColor=colors.HexColor("#1e3a8a"),
        spaceBefore=12,
        spaceAfter=6
    )
    body_style = styles["BodyText"]
    body_style.leading = 14
    story = [
        Paragraph("Student Academic Report", title_style),
        Paragraph(
            f"<b>Student:</b> {escape(student.full_name)}<br/>"
            f"<b>Register number:</b> {escape(student.register_no)}<br/>"
            f"<b>Department:</b> {escape(student.department)} · "
            f"<b>Semester:</b> {student.semester}",
            body_style
        ),
        Spacer(1, 0.18 * inch)
    ]

    attendance_records = Attendance.query.filter_by(
        student_id=student.id
    ).all()
    approved_adjustments = AttendanceAdjustment.query.filter_by(
        student_id=student.id,
        status="approved"
    ).all()
    records_by_course = {}
    adjustments_by_course = {}
    for record in attendance_records:
        records_by_course.setdefault(record.course_id, []).append(record)
    for adjustment in approved_adjustments:
        adjustments_by_course.setdefault(adjustment.course_id, []).append(adjustment)
    present_total = 0
    session_total = 0
    attendance_by_course = {}
    for course_id, records in records_by_course.items():
        present, total = adjusted_attendance_totals(
            records,
            adjustments_by_course.get(course_id, [])
        )
        attendance_by_course[course_id] = (
            round(present * 100 / total, 2) if total else None
        )
        present_total += present
        session_total += total
    overall_attendance = (
        f"{present_total * 100 / session_total:.2f}%"
        if session_total else "No attendance recorded"
    )
    average_score = db.session.query(
        func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
    ).select_from(Mark).join(
        Assessment,
        Assessment.id == Mark.assessment_id
    ).filter(
        Mark.student_id == student.id,
        Assessment.max_marks > 0
    ).scalar()
    average_score_text = (
        f"{float(average_score):.2f}%"
        if average_score is not None else "No assessment marks recorded"
    )
    story.extend([
        Paragraph("Current summary", section_style),
        Paragraph(
            f"<b>Recorded assessment average:</b> {average_score_text}<br/>"
            f"<b>Adjusted attendance:</b> {overall_attendance}",
            body_style
        )
    ])

    course_scores = db.session.query(
        Course.id,
        Course.course_name,
        Course.course_code,
        func.avg(Mark.marks_obtained * 100.0 / Assessment.max_marks)
    ).join(
        Enrollment, Enrollment.course_id == Course.id
    ).outerjoin(
        Assessment, Assessment.course_id == Course.id
    ).outerjoin(
        Mark,
        (Mark.assessment_id == Assessment.id)
        & (Mark.student_id == student.id)
    ).filter(
        Enrollment.student_id == student.id,
        Assessment.max_marks > 0
    ).group_by(
        Course.id,
        Course.course_name,
        Course.course_code
    ).order_by(Course.course_name).all()
    course_rows = [[
        Paragraph("<b>Course</b>", body_style),
        Paragraph("<b>Attendance</b>", body_style),
        Paragraph("<b>Average marks</b>", body_style)
    ]]
    for course_id, course_name, course_code, score in course_scores:
        course_rows.append([
            Paragraph(
                f"{escape(course_name)} ({escape(course_code)})",
                body_style
            ),
            (
                f"{attendance_by_course[course_id]:.2f}%"
                if attendance_by_course.get(course_id) is not None
                else "—"
            ),
            f"{float(score):.2f}%"
        ])
    if len(course_rows) == 1:
        course_rows.append(["No course marks recorded", "—", "—"])
    story.extend([
        Paragraph("Attendance vs. marks by course", section_style),
        Table(course_rows, colWidths=[3.5 * inch, 1.2 * inch, 1.5 * inch])
    ])

    results = db.session.query(
        StudentSemesterResult,
        AcademicPeriod
    ).join(
        AcademicPeriod,
        AcademicPeriod.id == StudentSemesterResult.period_id
    ).filter(
        StudentSemesterResult.student_id == student.id
    ).order_by(AcademicPeriod.start_date).all()
    result_rows = [[
        Paragraph("<b>Academic year</b>", body_style),
        Paragraph("<b>Semester</b>", body_style),
        Paragraph("<b>Final score</b>", body_style),
        Paragraph("<b>Failed subjects</b>", body_style)
    ]]
    for result, period in results:
        result_rows.append([
            escape(period.academic_year),
            str(period.semester),
            f"{result.final_percentage}%",
            str(result.failed_subjects)
        ])
    if len(result_rows) == 1:
        result_rows.append(["No completed semester results", "—", "—", "—"])
    story.extend([
        Paragraph("Semester performance timeline", section_style),
        Table(result_rows, colWidths=[
            2.8 * inch,
            1.0 * inch,
            1.2 * inch,
            1.2 * inch
        ])
    ])

    latest_predictions = PredictionHistory.query.filter_by(
        student_id=student.id
    ).order_by(PredictionHistory.predicted_at.desc()).limit(5).all()
    if latest_predictions:
        prediction_rows = [[
            Paragraph("<b>Checkpoint</b>", body_style),
            Paragraph("<b>Predicted score</b>", body_style),
            Paragraph("<b>Risk</b>", body_style),
            Paragraph("<b>Risk probability</b>", body_style)
        ]]
        for prediction in latest_predictions:
            prediction_rows.append([
                f"{prediction.stage.title()} · {prediction.checkpoint_percent}%",
                f"{prediction.predicted_final_percentage}%",
                escape(prediction.predicted_risk_level),
                f"{prediction.risk_probability}%"
            ])
        story.extend([
            Paragraph("Recent model estimates", section_style),
            Table(prediction_rows, colWidths=[
                1.8 * inch,
                1.4 * inch,
                1.6 * inch,
                1.4 * inch
            ]),
            Spacer(1, 0.08 * inch),
            Paragraph(
                "Predictions are estimates from historical records available at "
                "each checkpoint; they are not final grades or causal conclusions.",
                styles["Italic"]
            )
        ])

    for table in (item for item in story if isinstance(item, Table)):
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eff6ff")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#172554")),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dbe3ef")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
                colors.white,
                colors.HexColor("#f8fafc")
            ]),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6)
        ]))

    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.6 * inch,
        leftMargin=0.6 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title=f"Academic report - {student.register_no}"
    )
    document.build(story)
    buffer.seek(0)
    return buffer
