import random
import secrets
from datetime import date, datetime, time, timedelta

import click
from sqlalchemy import and_
from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.academic_setting import AcademicSetting
from models.assessment import Assessment
from models.attendance import Attendance
from models.course import Course
from models.enrollment import Enrollment
from models.faculty import Faculty
from models.faculty_course_assignment import FacultyCourseAssignment
from models.marks import Mark
from models.student import Student
from models.user import User
from services.policies import DEFAULT_SETTINGS
from services.academic_catalog import (
    COURSE_CATALOG,
    DESIGNATIONS,
    FACULTY_FIRST_NAMES,
    FACULTY_SPECIALIZATIONS,
    QUALIFICATIONS,
    SEMESTER_DETAILS,
    STUDENT_FIRST_NAMES,
    STUDENT_LAST_NAMES
)


SEED_KEY = "demo_seed_v2"
RANDOM_SEED = 20261215
DEPARTMENT = "Computer Science and Engineering"
SECTIONS = ("A", "B", "C")
GENDERS = ("Female", "Male", "Non-binary", "Prefer not to say")


def _term_for_semester(semester):
    year = 2022 + (semester - 1) // 2
    half = (semester - 1) % 2
    academic_year = f"DEMO-{year}-{year + 1}"
    start_date = date(year, 1 if half == 0 else 7, 15)
    return academic_year, start_date, start_date + timedelta(days=120)


def _clamp(value, lower=0.0, upper=100.0):
    return max(lower, min(upper, value))


def _selected_course_catalog(course_count):
    indices = (
        [0]
        if course_count == 1
        else [
            round(index * (len(COURSE_CATALOG) - 1) / (course_count - 1))
            for index in range(course_count)
        ]
    )
    selected = []
    semester_counts = {}
    for index in indices:
        semester, name, course_type, credits, specialization = COURSE_CATALOG[index]
        semester_counts[semester] = semester_counts.get(semester, 0) + 1
        course_code = f"CSE-S{semester:02d}-{semester_counts[semester]:02d}"
        selected.append({
            "semester": semester,
            "name": name,
            "course_type": course_type,
            "credits": credits,
            "specialization": specialization,
            "course_code": course_code
        })
    return selected


def _course_regulations(course_type):
    hours_by_type = {
        "theory": (3, 1, 0),
        "practical": (2, 0, 2),
        "laboratory": (0, 0, 3),
        "project": (0, 1, 4),
        "elective": (3, 0, 0),
        "internship": (0, 0, 6)
    }
    marks_by_type = {
        "theory": (40, 60, 40),
        "practical": (50, 50, 40),
        "laboratory": (60, 40, 50),
        "project": (50, 50, 50),
        "elective": (40, 60, 40),
        "internship": (100, 0, 50)
    }
    lecture_hours, tutorial_hours, practical_hours = hours_by_type[course_type]
    internal_max, external_max, passing_marks = marks_by_type[course_type]
    return {
        "lecture_hours": lecture_hours,
        "tutorial_hours": tutorial_hours,
        "practical_hours": practical_hours,
        "internal_max_marks": internal_max,
        "external_max_marks": external_max,
        "total_max_marks": internal_max + external_max,
        "minimum_passing_marks": passing_marks
    }


def _course_category(course_type):
    return {
        "theory": "core",
        "practical": "core",
        "laboratory": "lab",
        "project": "project",
        "elective": "elective",
        "internship": "elective"
    }[course_type]


def _student_full_name(number):
    first_name = STUDENT_FIRST_NAMES[(number - 1) % len(STUDENT_FIRST_NAMES)]
    last_name_index = (number - 1) // len(STUDENT_FIRST_NAMES)
    return f"{first_name} {STUDENT_LAST_NAMES[last_name_index]}"


def _faculty_full_name(number):
    first_name = FACULTY_FIRST_NAMES[(number - 1) % len(FACULTY_FIRST_NAMES)]
    last_name_index = (number - 1) // len(FACULTY_FIRST_NAMES)
    return f"{first_name} {STUDENT_LAST_NAMES[last_name_index]}"


def _add_default_settings():
    for key, value in DEFAULT_SETTINGS.items():
        if not AcademicSetting.query.filter_by(key=key).first():
            db.session.add(AcademicSetting(key=key, value=value))


def register_demo_seed_command(app):
    @app.cli.command("seed-demo-data")
    @click.option(
        "--confirm",
        is_flag=True,
        help="Required to create the fictional demo records."
    )
    @click.option(
        "--students",
        type=click.IntRange(min=1, max=1000),
        default=1000,
        show_default=True
    )
    @click.option(
        "--faculty",
        type=click.IntRange(min=1, max=500),
        default=50,
        show_default=True
    )
    @click.option("--courses", type=click.IntRange(min=8, max=60), default=60, show_default=True)
    def seed_demo_data(confirm, students, faculty, courses):
        """Create reproducible fictional academic records; never resets existing data."""
        if not confirm:
            raise click.ClickException(
                "No records were created. Review the target database, then rerun with --confirm."
            )
        if db.engine.dialect.name != "sqlite":
            raise click.ClickException(
                "Synthetic demo data generation is disabled for non-SQLite databases. "
                "Configure an isolated SQLite database with DATABASE_URL before seeding."
            )

        marker = AcademicSetting.query.filter_by(key=SEED_KEY).first()
        if marker:
            click.echo("Demo data is already seeded; no changes were made.")
            return

        selected_courses = _selected_course_catalog(courses)
        student_usernames = [
            f"sri2026_{number:04d}" for number in range(1, students + 1)
        ]
        faculty_usernames = [
            f"fac2026_{number:04d}" for number in range(1, faculty + 1)
        ]
        course_codes = [course["course_code"] for course in selected_courses]
        academic_years = sorted({
            _term_for_semester(semester)[0] for semester in range(1, 9)
        })
        required_specializations = {
            course["specialization"] for course in selected_courses
        }
        available_specializations = {
            FACULTY_SPECIALIZATIONS[index % len(FACULTY_SPECIALIZATIONS)]
            for index in range(faculty)
        }
        missing_specializations = required_specializations - available_specializations
        if missing_specializations:
            missing = ", ".join(sorted(missing_specializations))
            raise click.ClickException(
                "Increase --faculty to cover every selected course specialization. "
                f"Missing coverage: {missing}."
            )
        existing_data = db.session.query(User.id).filter(
            User.username.in_(student_usernames + faculty_usernames)
        ).first()
        existing_data = existing_data or db.session.query(Course.id).filter(
            Course.course_code.in_(course_codes)
        ).first()
        existing_data = existing_data or db.session.query(AcademicPeriod.id).filter(
            and_(
                AcademicPeriod.academic_year.in_(academic_years),
                AcademicPeriod.semester.between(1, 8)
            )
        ).first()
        db.session.rollback()
        if existing_data:
            raise click.ClickException(
                "Partial or conflicting demo data exists without its seed marker; "
                "no records were changed."
            )

        rng = random.Random(RANDOM_SEED)
        try:
            with db.session.begin():
                faculty_users = []
                for number in range(1, faculty + 1):
                    username = f"fac2026_{number:04d}"
                    user = User(
                        username=username,
                        email=f"{username}@example.test",
                        role="faculty",
                        is_active=True,
                        must_change_password=True
                    )
                    user.set_password(secrets.token_urlsafe(32))
                    faculty_users.append(user)
                db.session.add_all(faculty_users)
                db.session.flush()

                faculty_records = [
                    Faculty(
                        user_id=user.id,
                        faculty_code=f"FAC2026-{number:04d}",
                        full_name=_faculty_full_name(number),
                        email=user.email,
                        department=DEPARTMENT,
                        phone_number=f"+155510{number:05d}",
                        designation=DESIGNATIONS[(number - 1) % len(DESIGNATIONS)],
                        specialization=FACULTY_SPECIALIZATIONS[
                            (number - 1) % len(FACULTY_SPECIALIZATIONS)
                        ],
                        qualification=QUALIFICATIONS[
                            (number - 1) % len(QUALIFICATIONS)
                        ],
                        experience_years=1 + (number * 7) % 35
                    )
                    for number, user in enumerate(faculty_users, start=1)
                ]
                db.session.add_all(faculty_records)
                db.session.flush()
                faculty_by_specialization = {}
                faculty_workload = {faculty_member.id: 0 for faculty_member in faculty_records}
                for faculty_member in faculty_records:
                    faculty_by_specialization.setdefault(
                        faculty_member.specialization,
                        []
                    ).append(faculty_member)

                student_users = []
                student_semesters = {}
                for number in range(1, students + 1):
                    semester = ((number - 1) % 8) + 1
                    username = f"sri2026_{number:04d}"
                    user = User(
                        username=username,
                        email=f"{username}@example.test",
                        role="student",
                        is_active=True,
                        must_change_password=True
                    )
                    user.set_password(secrets.token_urlsafe(32))
                    student_users.append(user)
                    student_semesters[number] = semester
                db.session.add_all(student_users)
                db.session.flush()

                student_records = []
                for number, user in enumerate(student_users, start=1):
                    semester = student_semesters[number]
                    admission_year = 2026 - ((semester - 1) // 2)
                    student_records.append(Student(
                        user_id=user.id,
                        register_no=f"CSE2026-{number:04d}",
                        full_name=_student_full_name(number),
                        email=user.email,
                        department=DEPARTMENT,
                        semester=semester,
                        phone_number=f"+155520{number:05d}",
                        gender=GENDERS[(number - 1) % len(GENDERS)],
                        date_of_birth=date(
                            2000 + rng.randrange(9),
                            rng.randint(1, 12),
                            rng.randint(1, 28)
                        ),
                        admission_year=admission_year,
                        academic_batch=f"CSE-{admission_year}",
                        section=SECTIONS[((number - 1) // 8) % len(SECTIONS)],
                        parent_name=f"Demo Guardian {number:04d}",
                        parent_email=f"guardian.{number:04d}@example.test"
                    ))
                db.session.add_all(student_records)
                db.session.flush()

                periods = {}
                for semester in range(1, 9):
                    academic_year, start_date, end_date = _term_for_semester(semester)
                    period = AcademicPeriod(
                        academic_year=academic_year,
                        semester=semester,
                        semester_name=SEMESTER_DETAILS[semester],
                        start_date=start_date,
                        end_date=end_date,
                        examination_status="completed",
                        is_active=False
                    )
                    periods[semester] = period
                db.session.add_all(periods.values())
                db.session.flush()

                courses_by_semester = {semester: [] for semester in range(1, 9)}
                assignment_records = []
                course_difficulty = {}
                for catalog_course in selected_courses:
                    semester = catalog_course["semester"]
                    candidates = faculty_by_specialization.get(
                        catalog_course["specialization"],
                        []
                    )
                    if not candidates:
                        raise click.ClickException(
                            "No qualified faculty is available for "
                            f"{catalog_course['name']}."
                        )
                    faculty_record = min(
                        candidates,
                        key=lambda candidate: (
                            faculty_workload[candidate.id],
                            candidate.faculty_code
                        )
                    )
                    faculty_workload[faculty_record.id] += 1
                    regulations = _course_regulations(
                        catalog_course["course_type"]
                    )
                    course = Course(
                        course_code=catalog_course["course_code"],
                        course_name=catalog_course["name"],
                        faculty_id=faculty_record.id,
                        semester=semester,
                        department=DEPARTMENT,
                        credits=catalog_course["credits"],
                        description=(
                            f"Fictional CSE demonstration course: "
                            f"{catalog_course['name']}."
                        ),
                        course_type=catalog_course["course_type"],
                        category=_course_category(catalog_course["course_type"]),
                        is_active=True,
                        **regulations
                    )
                    courses_by_semester[semester].append(course)
                    assignment_records.append((course, faculty_record))
                db.session.add_all(
                    course
                    for semester_courses in courses_by_semester.values()
                    for course in semester_courses
                )
                db.session.flush()
                for course, faculty_record in assignment_records:
                    db.session.add(FacultyCourseAssignment(
                        course_id=course.id,
                        faculty_id=faculty_record.id,
                        is_primary=True,
                        reason="Specialization-matched synthetic allocation."
                    ))
                    course_difficulty[course.id] = rng.uniform(-5.0, 5.0)

                assessments_by_course = {}
                assessment_records = []
                for semester, semester_courses in courses_by_semester.items():
                    period = periods[semester]
                    duration_days = (period.end_date - period.start_date).days
                    for course in semester_courses:
                        assessments_by_course[course] = []
                        internal_max = float(course.internal_max_marks)
                        first_internal = round(internal_max / 2, 2)
                        assessment_specs = [
                            ("Internal Assessment", "internal", first_internal, 25),
                            (
                                "Assignment",
                                "assignment",
                                round(internal_max - first_internal, 2),
                                50
                            )
                        ]
                        if float(course.external_max_marks) > 0:
                            assessment_specs.append((
                                "External Examination",
                                "final",
                                float(course.external_max_marks),
                                90
                            ))
                        for title, category, max_marks, checkpoint in assessment_specs:
                            assessment = Assessment(
                                course_id=course.id,
                                title=title,
                                category=category,
                                max_marks=max_marks,
                                assessment_date=period.start_date + timedelta(
                                    days=round(duration_days * checkpoint / 100)
                                ),
                                created_at=datetime.combine(
                                    period.start_date,
                                    time.min
                                )
                            )
                            assessments_by_course[course].append(assessment)
                            assessment_records.append(assessment)
                db.session.add_all(assessment_records)
                db.session.flush()

                results = []
                enrollments = []
                attendance_records = []
                marks = []
                for number, student in enumerate(student_records, start=1):
                    current_semester = student_semesters[number]
                    base_ability = _clamp(rng.gauss(68, 13), 25, 95)
                    terms = [current_semester]
                    if current_semester > 1:
                        terms.insert(0, current_semester - 1)

                    for semester in terms:
                        period = periods[semester]
                        term_ability = _clamp(
                            base_ability + (semester - current_semester) * 3,
                            20,
                            98
                        )
                        subject_scores = []
                        failed_subjects = 0
                        for course in courses_by_semester[semester]:
                            enrollments.append(Enrollment(
                                student_id=student.id,
                                course_id=course.id,
                                academic_year=period.academic_year,
                                created_at=datetime.combine(
                                    period.start_date,
                                    time.min
                                )
                            ))
                            attendance_probability = _clamp(
                                0.55 + term_ability * 0.004,
                                0.55,
                                0.97
                            )
                            attended = 0
                            session_count = 12
                            for session_index in range(session_count):
                                session_date = period.start_date + timedelta(
                                    days=5 + session_index * 9
                                )
                                session_recorded_at = datetime.combine(
                                    session_date,
                                    time(18, 0)
                                )
                                is_present = rng.random() < attendance_probability
                                attended += int(is_present)
                                attendance_records.append(Attendance(
                                    student_id=student.id,
                                    course_id=course.id,
                                    attendance_date=session_date,
                                    status="present" if is_present else "absent",
                                    created_at=session_recorded_at,
                                    updated_at=session_recorded_at
                                ))

                            attendance_percentage = attended * 100.0 / session_count
                            subject_obtained = 0.0
                            subject_maximum = 0.0
                            for assessment in assessments_by_course[course]:
                                score_percentage = _clamp(
                                    term_ability * 0.74
                                    + attendance_percentage * 0.26
                                    + course_difficulty[course.id]
                                    + rng.gauss(0, 8)
                                )
                                score = round(
                                    float(assessment.max_marks)
                                    * score_percentage / 100,
                                    2
                                )
                                subject_obtained += score
                                subject_maximum += float(assessment.max_marks)
                                marks.append(Mark(
                                    student_id=student.id,
                                    assessment_id=assessment.id,
                                    marks_obtained=score,
                                    recorded_at=datetime.combine(
                                        assessment.assessment_date,
                                        time(18, 0)
                                    ),
                                    updated_at=datetime.combine(
                                        assessment.assessment_date,
                                        time(18, 0)
                                    )
                                ))
                            subject_percentage = (
                                subject_obtained / subject_maximum * 100
                            )
                            subject_scores.append(subject_percentage)
                            passing_percentage = (
                                float(course.minimum_passing_marks)
                                / float(course.total_max_marks)
                                * 100
                            )
                            failed_subjects += int(
                                subject_percentage < passing_percentage
                            )

                        final_percentage = sum(subject_scores) / len(subject_scores)
                        results.append(StudentSemesterResult(
                            student_id=student.id,
                            period_id=period.id,
                            final_percentage=round(final_percentage, 2),
                            gpa=round(min(4.0, final_percentage / 25), 2),
                            failed_subjects=failed_subjects,
                            created_at=datetime.combine(
                                period.end_date,
                                time(23, 59)
                            ),
                            updated_at=datetime.combine(
                                period.end_date,
                                time(23, 59)
                            )
                        ))
                    if number % 50 == 0:
                        db.session.add_all(enrollments)
                        db.session.add_all(attendance_records)
                        db.session.add_all(marks)
                        db.session.add_all(results)
                        db.session.flush()
                        enrollments.clear()
                        attendance_records.clear()
                        marks.clear()
                        results.clear()

                db.session.add_all(enrollments)
                db.session.add_all(attendance_records)
                db.session.add_all(marks)
                db.session.add_all(results)
                _add_default_settings()
                db.session.add(AcademicSetting(
                    key=SEED_KEY,
                    value={
                        "version": 2,
                        "seed": RANDOM_SEED,
                        "students": students,
                        "faculty": faculty,
                        "courses": courses
                    }
                ))
        except SQLAlchemyError as error:
            db.session.rollback()
            raise click.ClickException(
                f"Demo data could not be committed: {error}"
            ) from error

        click.echo(
            f"Created {students} fictional students, {faculty} faculty, "
            f"{courses} courses, academic records, attendance, marks, and "
            "semester outcomes. No credentials were exported or emailed. "
            "Run export-activation-codes only when ready to distribute access."
        )
