import csv
import io
import os
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from app import create_app
from extensions import db
from models.academic_alert import AcademicAlert
from models.academic_alert import AcademicAlert, StudentSupportAction
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.assessment import Assessment
from models.academic_setting import AcademicSetting
from models.audit_log import AuditLog
from models.attendance import Attendance
from models.attendance_adjustment import AttendanceAdjustment
from models.course import Course
from models.enrollment import Enrollment
from models.faculty import Faculty
from models.faculty_course_assignment import FacultyCourseAssignment
from models.marks import Mark
from models.password_reset_token import PasswordResetToken
from models.student import Student
from models.user import User
from models.notification import Notification
from models.prediction import ModelVersion, PredictionHistory
from services.accounts import create_password_reset_token, utc_now
from services.attendance import adjusted_attendance_percentage
from services.policies import (
    classify_academic_risk,
    classify_attendance,
    classify_performance,
    get_policies
)


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
            "MAX_LOGIN_ATTEMPTS": 3,
            "LOGIN_LOCKOUT_MINUTES": 15,
            "PASSWORD_RESET_TOKEN_TTL_MINUTES": 30,
            "MAIL_SERVER": None,
            "MAIL_DEFAULT_SENDER": None,
            "PUBLIC_BASE_URL": ""
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            self.assertEqual(db.engine.url.drivername, "sqlite")
            db.create_all()
            self.user = User(
                username="test-student",
                email="student@example.test",
                role="student",
                is_active=True
            )
            self.user.set_password("ExistingStrongPassword42!")
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_login_page_explains_missing_admin_bootstrap(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"no administrator account exists", response.data.lower())

        with self.app.app_context():
            admin = User(
                username="existing-admin",
                email="existing-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("ExistingAdminPassword123!")
            db.session.add(admin)
            db.session.commit()
        response = self.client.get("/login")
        self.assertNotIn(b"no administrator account exists", response.data.lower())

    def test_login_lockout_and_expired_lock_reset(self):
        for _ in range(3):
            response = self.client.post(
                "/login",
                data={"username": "test-student", "password": "wrong"}
            )
            self.assertEqual(response.status_code, 401)

        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            self.assertEqual(user.failed_login_attempts, 3)
            self.assertIsNotNone(user.locked_until)
            user.locked_until = utc_now() - timedelta(minutes=1)
            db.session.commit()

        response = self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            self.assertEqual(user.failed_login_attempts, 0)
            self.assertIsNone(user.locked_until)

    def test_forced_password_change_blocks_dashboard_until_updated(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            user.must_change_password = True
            db.session.commit()

        response = self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/change-password", response.location)

        response = self.client.get("/student/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/change-password", response.location)

        response = self.client.post(
            "/account/change-password",
            data={
                "current_password": "ExistingStrongPassword42!",
                "password": "NewStrongPassword987!",
                "confirm_password": "NewStrongPassword987!"
            }
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            self.assertFalse(user.must_change_password)
            self.assertTrue(user.check_password("NewStrongPassword987!"))

    def test_deactivated_account_session_is_logged_out(self):
        self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            user.is_active = False
            db.session.commit()

        response = self.client.get("/student/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_password_reset_token_is_single_use(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            raw_token, record = create_password_reset_token(user, 30)
            db.session.add(record)
            db.session.commit()

        response = self.client.post(
            f"/account/reset-password/{raw_token}",
            data={
                "password": "ResetStrongPassword987!",
                "confirm_password": "ResetStrongPassword987!"
            }
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = PasswordResetToken.query.one()
            self.assertTrue(user.check_password("ResetStrongPassword987!"))
            self.assertIsNotNone(token.used_at)

        response = self.client.get(f"/account/reset-password/{raw_token}")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/forgot-password", response.location)

    def test_reset_request_reports_unconfigured_email(self):
        response = self.client.post(
            "/account/forgot-password",
            data={"email": "student@example.test"}
        )
        self.assertEqual(response.status_code, 503)

    def test_create_admin_cli_requires_interactive_strong_password(self):
        runner = self.app.test_cli_runner()
        result = runner.invoke(
            args=["create-admin"],
            input=(
                "campus-admin\n"
                "admin@example.test\n"
                "BootstrappedAdminPassword123!\n"
                "BootstrappedAdminPassword123!\n"
            )
        )
        self.assertEqual(result.exit_code, 0, result.output)

        with self.app.app_context():
            admin = User.query.filter_by(role="admin").one()
            self.assertTrue(admin.check_password("BootstrappedAdminPassword123!"))
            self.assertFalse(admin.must_change_password)

    def test_student_creation_uses_pending_activation_not_shared_password(self):
        with self.app.app_context():
            admin = User(
                username="test-admin",
                email="admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("AdministratorPassword123!")
            db.session.add(admin)
            db.session.commit()

        self.client.post(
            "/login",
            data={
                "username": "test-admin",
                "password": "AdministratorPassword123!"
            }
        )
        response = self.client.post(
            "/admin/students/add",
            data={
                "username": "new-student",
                "email": "new-student@example.test",
                "register_no": "REG-100",
                "full_name": "New Student",
                "department": "Computer Science",
                "semester": "1"
            }
        )
        self.assertEqual(response.status_code, 302)

        with self.app.app_context():
            user = User.query.filter_by(username="new-student").one()
            student = Student.query.filter_by(user_id=user.id).one()
            self.assertEqual(student.email, user.email)
            self.assertTrue(user.must_change_password)
            self.assertFalse(user.check_password(""))
            self.assertEqual(
                PasswordResetToken.query.filter_by(user_id=user.id).count(),
                0
            )
            self.assertTrue(
                AuditLog.query.filter_by(action="student_created").first()
            )

    def test_activation_export_creates_usable_link_in_private_directory(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            user.must_change_password = True
            db.session.commit()

        with tempfile.TemporaryDirectory() as temporary_directory:
            self.app.instance_path = temporary_directory
            self.app.config["PUBLIC_BASE_URL"] = "https://academic.example.test"
            result = self.app.test_cli_runner().invoke(
                args=["export-activation-codes"]
            )
            self.assertEqual(result.exit_code, 0, result.output)

            export_path = result.output.split(" to ", 1)[1].split(". Links expire", 1)[0]
            self.assertTrue(os.path.isfile(export_path))
            with open(export_path, newline="", encoding="utf-8") as exported:
                activation = next(csv.DictReader(exported))
            self.assertEqual(activation["username"], "test-student")
            token = activation["activation_url"].rsplit("/", 1)[1]

            response = self.client.post(
                f"/account/reset-password/{token}",
                data={
                    "password": "ActivationPassword987!",
                    "confirm_password": "ActivationPassword987!"
                }
            )
            self.assertEqual(response.status_code, 302)
            with self.app.app_context():
                user = db.session.get(User, self.user_id)
                self.assertFalse(user.must_change_password)
                self.assertTrue(user.check_password("ActivationPassword987!"))

    def test_seed_command_requires_confirmation_and_is_idempotent(self):
        runner = self.app.test_cli_runner()
        not_confirmed = runner.invoke(
            args=["seed-demo-data", "--students", "16", "--faculty", "20", "--courses", "8"]
        )
        self.assertNotEqual(not_confirmed.exit_code, 0)
        with self.app.app_context():
            self.assertEqual(
                User.query.filter(User.username.like("sri2026_%")).count(),
                0
            )

        args = [
            "seed-demo-data",
            "--confirm",
            "--students", "16",
            "--faculty", "20",
            "--courses", "8"
        ]
        seeded = runner.invoke(args=args)
        self.assertEqual(seeded.exit_code, 0, seeded.output)
        repeated = runner.invoke(args=args)
        self.assertEqual(repeated.exit_code, 0, repeated.output)
        self.assertIn("already seeded", repeated.output)

        with self.app.app_context():
            self.assertEqual(
                User.query.filter(User.username.like("sri2026_%")).count(),
                16
            )
            self.assertEqual(
                User.query.filter(User.username.like("fac2026_%")).count(),
                20
            )
            self.assertEqual(Course.query.filter(
                Course.course_code.like("CSE-S%")
            ).count(), 8)
            self.assertEqual(
                Faculty.query.filter(Faculty.faculty_code.like("FAC2026-%")).count(),
                20
            )
            self.assertEqual(FacultyCourseAssignment.query.count(), 8)
            self.assertEqual(
                db.session.query(Course.semester).distinct().count(),
                8
            )
            self.assertEqual(
                Student.query.with_entities(Student.full_name).distinct().count(),
                16
            )
            self.assertEqual(
                Student.query.filter(
                    Student.phone_number.isnot(None),
                    Student.gender.isnot(None),
                    Student.date_of_birth.isnot(None),
                    Student.admission_year.isnot(None),
                    Student.academic_batch.isnot(None),
                    Student.section.isnot(None)
                ).count(),
                16
            )
            self.assertGreater(Attendance.query.count(), 0)
            self.assertGreater(Mark.query.count(), 0)
            self.assertGreater(StudentSemesterResult.query.count(), 0)
            self.assertEqual(
                User.query.filter(
                    User.username.like("sri2026_%"),
                    User.must_change_password.is_(True)
                ).count(),
                16
            )
            self.assertEqual(
                PasswordResetToken.query.join(User).filter(
                    User.username.like("sri2026_%")
                ).count(),
                0
            )
            result = StudentSemesterResult.query.first()
            period = result.period
            average_mark = db.session.query(
                db.func.sum(Mark.marks_obtained) * 100
                / db.func.sum(Assessment.max_marks)
            ).select_from(Mark).join(
                Assessment, Mark.assessment_id == Assessment.id
            ).join(
                Course, Assessment.course_id == Course.id
            ).join(
                Enrollment, Enrollment.course_id == Course.id
            ).filter(
                Mark.student_id == result.student_id,
                Enrollment.student_id == result.student_id,
                Enrollment.academic_year == period.academic_year,
                Course.semester == period.semester
            ).scalar()
            self.assertAlmostEqual(
                float(result.final_percentage),
                float(average_mark),
                delta=0.01
            )

    def test_demo_seed_refuses_non_sqlite_database(self):
        with self.app.app_context():
            with patch.object(db.engine.dialect, "name", "mysql"):
                result = self.app.test_cli_runner().invoke(args=[
                    "seed-demo-data",
                    "--confirm",
                    "--students", "8",
                    "--faculty", "20",
                    "--courses", "8"
                ])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("disabled for non-SQLite databases", result.output)
        with self.app.app_context():
            self.assertEqual(User.query.filter_by(role="student").count(), 1)

    def test_faculty_scope_and_validated_marks_and_attendance(self):
        with self.app.app_context():
            student_user = db.session.get(User, self.user_id)
            student = Student(
                user_id=student_user.id,
                register_no="REG-SECURE-1",
                full_name="Scoped Student",
                email=student_user.email,
                department="Computer Science",
                semester=1
            )
            faculty_users = []
            faculty_profiles = []
            for suffix in ("owner", "other"):
                user = User(
                    username=f"faculty-{suffix}",
                    email=f"faculty-{suffix}@example.test",
                    role="faculty",
                    is_active=True
                )
                user.set_password("FacultyAccountPassword123!")
                faculty_users.append(user)
                db.session.add(user)
            db.session.add_all(faculty_users)
            db.session.flush()
            for number, user in enumerate(faculty_users, start=1):
                profile = Faculty(
                    user_id=user.id,
                    faculty_code=f"FAC-TEST-{number}",
                    full_name=f"Faculty {number}",
                    email=user.email,
                    department="Computer Science"
                )
                faculty_profiles.append(profile)
            db.session.add_all([student] + faculty_profiles)
            db.session.flush()

            course = Course(
                course_code="CSE-TEST-1",
                course_name="Test Course",
                faculty_id=faculty_profiles[0].id,
                semester=1,
                department="Computer Science",
                credits=3,
                category="core",
                is_active=True
            )
            db.session.add(course)
            db.session.flush()
            db.session.add(Enrollment(
                student_id=student.id,
                course_id=course.id,
                academic_year="2025-26"
            ))
            assessment = Assessment(
                course_id=course.id,
                title="Midterm",
                category="midterm",
                max_marks=50,
                assessment_date=date.today()
            )
            db.session.add(assessment)
            db.session.commit()
            student_id = student.id
            course_id = course.id
            assessment_id = assessment.id

        self.client.post(
            "/login",
            data={
                "username": "faculty-other",
                "password": "FacultyAccountPassword123!"
            }
        )
        self.assertEqual(
            self.client.get(f"/faculty/courses/{course_id}").status_code,
            404
        )
        self.assertEqual(
            self.client.get(f"/faculty/assessments/{assessment_id}/marks").status_code,
            404
        )

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={
                "username": "faculty-owner",
                "password": "FacultyAccountPassword123!"
            }
        )
        invalid_mark = self.client.post(
            f"/faculty/assessments/{assessment_id}/marks",
            data={f"mark_{student_id}": "51", "mark_999999": "10"}
        )
        self.assertEqual(invalid_mark.status_code, 200)
        with self.app.app_context():
            self.assertEqual(Mark.query.filter_by(assessment_id=assessment_id).count(), 0)

        saved_mark = self.client.post(
            f"/faculty/assessments/{assessment_id}/marks",
            data={f"mark_{student_id}": "45", "mark_999999": "10"}
        )
        self.assertEqual(saved_mark.status_code, 302)
        with self.app.app_context():
            self.assertEqual(Mark.query.filter_by(assessment_id=assessment_id).count(), 1)

        future_date = (date.today() + timedelta(days=1)).isoformat()
        future_attendance = self.client.post(
            f"/faculty/courses/{course_id}/attendance",
            data={
                "attendance_date": future_date,
                f"attendance_{student_id}": "present"
            }
        )
        self.assertEqual(future_attendance.status_code, 302)
        with self.app.app_context():
            self.assertEqual(Attendance.query.filter_by(course_id=course_id).count(), 0)

        saved_attendance = self.client.post(
            f"/faculty/courses/{course_id}/attendance",
            data={
                "attendance_date": date.today().isoformat(),
                f"attendance_{student_id}": "absent",
                "attendance_999999": "present"
            }
        )
        self.assertEqual(saved_attendance.status_code, 302)
        with self.app.app_context():
            attendance = Attendance.query.filter_by(course_id=course_id).one()
            self.assertEqual(attendance.student_id, student_id)
            self.assertEqual(attendance.status, "absent")

    def test_bulk_student_csv_validates_all_rows_before_import(self):
        with self.app.app_context():
            admin = User(
                username="csv-admin",
                email="csv-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("CsvAdminPassword123!")
            db.session.add(admin)
            db.session.commit()
        self.client.post(
            "/login",
            data={
                "username": "csv-admin",
                "password": "CsvAdminPassword123!"
            }
        )

        valid_csv = (
            "username,email,register_no,full_name,department,semester\n"
            "csv-student1,csv1@example.test,CSV-001,CSV Student One,Computer Science,1\n"
            "csv-student2,csv2@example.test,CSV-002,CSV Student Two,Computer Science,2\n"
        )
        response = self.client.post(
            "/admin/students/import",
            data={"file": (io.BytesIO(valid_csv.encode("utf-8")), "students.csv")},
            content_type="multipart/form-data"
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            imported = User.query.filter(
                User.username.in_(["csv-student1", "csv-student2"])
            ).all()
            self.assertEqual(len(imported), 2)
            self.assertTrue(all(user.must_change_password for user in imported))

        duplicate_csv = (
            "username,email,register_no,full_name,department,semester\n"
            "csv-duplicate,csv-duplicate@example.test,CSV-003,Duplicate One,Computer Science,1\n"
            "csv-duplicate,csv-duplicate@example.test,CSV-003,Duplicate Two,Computer Science,1\n"
        )
        response = self.client.post(
            "/admin/students/import",
            data={"file": (io.BytesIO(duplicate_csv.encode("utf-8")), "duplicate.csv")},
            content_type="multipart/form-data"
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(User.query.filter_by(username="csv-duplicate").first())

    def test_admin_course_enrollment_workflow_preserves_academic_history(self):
        with self.app.app_context():
            student_user = db.session.get(User, self.user_id)
            student = Student(
                user_id=student_user.id,
                register_no="REG-COURSE-1",
                full_name="Course Student",
                email=student_user.email,
                department="Computer Science",
                semester=1,
                academic_batch="CSE-2025",
                section="A"
            )
            faculty_user = User(
                username="course-faculty",
                email="course-faculty@example.test",
                role="faculty",
                is_active=True
            )
            faculty_user.set_password("CourseFacultyPassword123!")
            second_faculty_user = User(
                username="course-faculty-2",
                email="course-faculty-2@example.test",
                role="faculty",
                is_active=True
            )
            second_faculty_user.set_password("CourseFacultyPassword456!")
            admin = User(
                username="course-admin",
                email="course-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("CourseAdminPassword123!")
            db.session.add_all([
                student,
                faculty_user,
                second_faculty_user,
                admin
            ])
            db.session.flush()
            db.session.add(Faculty(
                user_id=faculty_user.id,
                faculty_code="FAC-COURSE-1",
                full_name="Course Faculty",
                email=faculty_user.email,
                department="Computer Science"
            ))
            db.session.add(Faculty(
                user_id=second_faculty_user.id,
                faculty_code="FAC-COURSE-2",
                full_name="Second Course Faculty",
                email=second_faculty_user.email,
                department="Computer Science"
            ))
            db.session.commit()
            student_id = student.id
            faculty_id = Faculty.query.filter_by(user_id=faculty_user.id).one().id
            second_faculty_id = Faculty.query.filter_by(
                user_id=second_faculty_user.id
            ).one().id

        self.client.post(
            "/login",
            data={
                "username": "course-admin",
                "password": "CourseAdminPassword123!"
            }
        )
        roster = self.client.get(
            "/admin/students?semester=1&batch=CSE-2025&section=A"
        )
        self.assertEqual(roster.status_code, 200)
        self.assertIn(b"REG-COURSE-1", roster.data)
        invalid_course = self.client.post(
            "/admin/courses/add",
            data={
                "course_code": "CSE-INVALID",
                "course_name": "Invalid Course",
                "faculty_id": str(faculty_id),
                "semester": "9",
                "department": "Computer Science",
                "credits": "3",
                "category": "core"
            }
        )
        self.assertEqual(invalid_course.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(Course.query.filter_by(course_code="CSE-INVALID").first())

        created_course = self.client.post(
            "/admin/courses/add",
            data={
                "course_code": "CSE-VALID-1",
                "course_name": "Validated Course",
                "faculty_id": str(faculty_id),
                "semester": "1",
                "department": "Computer Science",
                "credits": "3",
                "category": "core"
            }
        )
        self.assertEqual(created_course.status_code, 302)
        with self.app.app_context():
            course = Course.query.filter_by(course_code="CSE-VALID-1").one()
            course_id = course.id
            self.assertEqual(
                FacultyCourseAssignment.query.filter_by(
                    course_id=course_id
                ).count(),
                1
            )

        reassigned = self.client.post(
            f"/admin/courses/{course_id}/edit",
            data={
                "course_code": "CSE-VALID-1",
                "course_name": "Validated Course",
                "faculty_id": str(second_faculty_id),
                "semester": "1",
                "department": "Computer Science",
                "credits": "3",
                "category": "core"
            }
        )
        self.assertEqual(reassigned.status_code, 302)
        with self.app.app_context():
            assignments = FacultyCourseAssignment.query.filter_by(
                course_id=course_id
            ).order_by(FacultyCourseAssignment.assigned_at).all()
            self.assertEqual(len(assignments), 2)
            assignments_by_faculty = {
                assignment.faculty_id: assignment for assignment in assignments
            }
            self.assertIsNotNone(assignments_by_faculty[faculty_id].unassigned_at)
            self.assertIsNone(
                assignments_by_faculty[second_faculty_id].unassigned_at
            )
        self.assertEqual(self.client.get("/admin/faculty").status_code, 200)
        self.assertEqual(self.client.get("/admin/courses").status_code, 200)

        enrolled = self.client.post(
            f"/admin/courses/{course_id}/enrollments",
            data={"student_id": str(student_id), "academic_year": "2025-26"}
        )
        self.assertEqual(enrolled.status_code, 302)
        with self.app.app_context():
            enrollment = Enrollment.query.filter_by(
                student_id=student_id,
                course_id=course_id
            ).one()
            db.session.add(Attendance(
                student_id=student_id,
                course_id=course_id,
                attendance_date=date.today(),
                status="present"
            ))
            db.session.commit()
            enrollment_id = enrollment.id

        removed = self.client.post(
            f"/admin/enrollments/{enrollment_id}/remove"
        )
        self.assertEqual(removed.status_code, 302)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Enrollment, enrollment_id))

        deactivated = self.client.post(f"/admin/courses/{course_id}/deactivate")
        self.assertEqual(deactivated.status_code, 302)
        with self.app.app_context():
            self.assertFalse(db.session.get(Course, course_id).is_active)

    def test_admin_configurable_thresholds_validate_and_apply(self):
        with self.app.app_context():
            admin = User(
                username="settings-admin",
                email="settings-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("SettingsAdminPassword123!")
            db.session.add(admin)
            db.session.commit()
        self.client.post(
            "/login",
            data={
                "username": "settings-admin",
                "password": "SettingsAdminPassword123!"
            }
        )
        self.assertEqual(self.client.get("/admin/settings/academic").status_code, 200)

        invalid = self.client.post(
            "/admin/settings/academic",
            data={
                "performance_excellent_min": "70",
                "performance_good_min": "85",
                "performance_average_min": "50",
                "risk_at_risk_below": "50",
                "risk_needs_attention_below": "65",
                "attendance_excellent_min": "90",
                "attendance_good_min": "85",
                "attendance_minimum_percent": "75",
                "attendance_critical_min": "65",
                "checkpoint_1": "25",
                "checkpoint_2": "50",
                "checkpoint_3": "75"
            }
        )
        self.assertEqual(invalid.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(
                AcademicSetting.query.filter_by(key="performance_thresholds").first()
            )

        valid = self.client.post(
            "/admin/settings/academic",
            data={
                "performance_excellent_min": "88",
                "performance_good_min": "72",
                "performance_average_min": "48",
                "risk_at_risk_below": "45",
                "risk_needs_attention_below": "64",
                "attendance_excellent_min": "92",
                "attendance_good_min": "86",
                "attendance_minimum_percent": "78",
                "attendance_critical_min": "66",
                "checkpoint_1": "20",
                "checkpoint_2": "50",
                "checkpoint_3": "80",
                "allow_exemptions": "on"
            }
        )
        self.assertEqual(valid.status_code, 302)
        with self.app.app_context():
            policies = get_policies()
            self.assertEqual(policies["prediction_checkpoints"], [20, 50, 80])
            self.assertFalse(policies["attendance_policy"]["allow_condonation"])
            self.assertEqual(
                classify_performance(50, policies["performance_thresholds"]),
                "Average"
            )
            self.assertEqual(
                classify_academic_risk(
                    55,
                    0,
                    policies["academic_risk_thresholds"]
                ),
                "Needs Attention"
            )
            self.assertEqual(
                classify_attendance(76, policies["attendance_policy"]),
                "Critical"
            )

    def test_admin_can_create_and_activate_academic_periods(self):
        with self.app.app_context():
            admin = User(
                username="period-admin",
                email="period-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("PeriodAdminPassword123!")
            db.session.add(admin)
            db.session.commit()
        self.client.post(
            "/login",
            data={
                "username": "period-admin",
                "password": "PeriodAdminPassword123!"
            }
        )
        self.assertEqual(self.client.get("/admin/academic-periods").status_code, 200)

        first = self.client.post(
            "/admin/academic-periods",
            data={
                "academic_year": "2026-27",
                "semester": "1",
                "start_date": "2026-01-15",
                "end_date": "2026-05-15",
                "is_active": "on"
            }
        )
        self.assertEqual(first.status_code, 302)
        with self.app.app_context():
            period = AcademicPeriod.query.one()
            self.assertTrue(period.is_active)
            period_id = period.id

        second = self.client.post(
            "/admin/academic-periods",
            data={
                "academic_year": "2026-27",
                "semester": "2",
                "start_date": "2026-07-15",
                "end_date": "2026-11-15",
                "is_active": "on"
            }
        )
        self.assertEqual(second.status_code, 302)
        with self.app.app_context():
            self.assertEqual(AcademicPeriod.query.filter_by(is_active=True).count(), 1)
            self.assertFalse(db.session.get(AcademicPeriod, period_id).is_active)

        invalid = self.client.post(
            "/admin/academic-periods",
            data={
                "academic_year": "2026-28",
                "semester": "2",
                "start_date": "2026-11-15",
                "end_date": "2026-07-15"
            }
        )
        self.assertEqual(invalid.status_code, 302)
        with self.app.app_context():
            self.assertEqual(AcademicPeriod.query.count(), 2)

    def test_attendance_adjustment_requires_review_and_queues_parent_notice(self):
        start = date.today() - timedelta(days=4)
        end = date.today() - timedelta(days=2)
        with self.app.app_context():
            student_user = db.session.get(User, self.user_id)
            student = Student(
                user_id=student_user.id,
                register_no="REG-ADJUST-1",
                full_name="Adjustment Student",
                email=student_user.email,
                department="Computer Science",
                semester=1,
                parent_email="guardian@example.test"
            )
            faculty_user = User(
                username="adjustment-faculty",
                email="adjustment-faculty@example.test",
                role="faculty",
                is_active=True
            )
            faculty_user.set_password("AdjustmentFacultyPassword123!")
            db.session.add_all([student, faculty_user])
            db.session.flush()
            faculty = Faculty(
                user_id=faculty_user.id,
                faculty_code="FAC-ADJUST-1",
                full_name="Adjustment Faculty",
                email=faculty_user.email,
                department="Computer Science"
            )
            db.session.add(faculty)
            db.session.flush()
            course = Course(
                course_code="CSE-ADJUST-1",
                course_name="Adjustment Course",
                faculty_id=faculty.id,
                semester=1,
                department="Computer Science",
                credits=3,
                category="core",
                is_active=True
            )
            db.session.add(course)
            db.session.flush()
            db.session.add(Enrollment(
                student_id=student.id,
                course_id=course.id,
                academic_year="2025-26"
            ))
            db.session.add_all([
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=start,
                    status="absent"
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=start + timedelta(days=1),
                    status="absent"
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=end,
                    status="present"
                )
            ])
            db.session.commit()
            student_id = student.id
            course_id = course.id
            faculty_username = faculty_user.username

        self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        request_response = self.client.post(
            "/student/attendance-adjustments",
            data={
                "course_id": str(course_id),
                "adjustment_type": "condonation",
                "sessions": "1",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "reason": "Documented medical absence."
            }
        )
        self.assertEqual(request_response.status_code, 302)
        with self.app.app_context():
            adjustment = AttendanceAdjustment.query.one()
            self.assertEqual(adjustment.status, "pending")
            adjustment_id = adjustment.id
            self.assertEqual(
                Notification.query.filter_by(
                    user_id=self.user_id,
                    delivery_channel="in_app"
                ).count(),
                1
            )

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={
                "username": faculty_username,
                "password": "AdjustmentFacultyPassword123!"
            }
        )
        self.assertEqual(self.client.get("/faculty/attendance-adjustments").status_code, 200)
        reviewed = self.client.post(
            f"/faculty/attendance-adjustments/{adjustment_id}/review",
            data={"decision": "approved"}
        )
        self.assertEqual(reviewed.status_code, 302)
        with self.app.app_context():
            adjustment = db.session.get(AttendanceAdjustment, adjustment_id)
            self.assertEqual(adjustment.status, "approved")
            records = Attendance.query.filter_by(
                student_id=student_id,
                course_id=course_id
            ).all()
            self.assertEqual(
                adjusted_attendance_percentage(records, [adjustment]),
                66.67
            )
            parent_notice = Notification.query.filter_by(
                recipient_email="guardian@example.test",
                delivery_channel="email"
            ).one()
            self.assertEqual(parent_notice.delivery_status, "queued")

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        duplicate = self.client.post(
            "/student/attendance-adjustments",
            data={
                "course_id": str(course_id),
                "adjustment_type": "medical_exemption",
                "sessions": "1",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "reason": "Overlapping request should be rejected."
            }
        )
        self.assertEqual(duplicate.status_code, 302)
        with self.app.app_context():
            self.assertEqual(AttendanceAdjustment.query.count(), 1)

    def test_in_app_notifications_are_scoped_to_the_signed_in_user(self):
        with self.app.app_context():
            other_user = User(
                username="notification-other",
                email="notification-other@example.test",
                role="student",
                is_active=True
            )
            other_user.set_password("NotificationPassword123!")
            db.session.add(other_user)
            db.session.flush()
            own_notification = Notification(
                user_id=self.user_id,
                notification_type="test",
                title="Own update",
                message="Visible to this user.",
                delivery_channel="in_app",
                delivery_status="queued"
            )
            other_notification = Notification(
                user_id=other_user.id,
                notification_type="test",
                title="Private update",
                message="Not visible to this user.",
                delivery_channel="in_app",
                delivery_status="queued"
            )
            db.session.add_all([own_notification, other_notification])
            db.session.commit()
            own_id = own_notification.id
            other_id = other_notification.id

        self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        response = self.client.get("/notifications")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Own update", response.data)
        self.assertNotIn(b"Private update", response.data)

        marked = self.client.post(f"/notifications/{own_id}/read")
        self.assertEqual(marked.status_code, 302)
        forbidden = self.client.post(f"/notifications/{other_id}/read")
        self.assertEqual(forbidden.status_code, 404)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Notification, own_id).read_at)
            self.assertIsNone(db.session.get(Notification, other_id).read_at)

    def test_early_warning_uses_only_observed_data_and_tracks_mentoring(self):
        today = date.today()
        with self.app.app_context():
            student_user = db.session.get(User, self.user_id)
            student = Student(
                user_id=student_user.id,
                register_no="REG-WARNING-1",
                full_name="At Risk Student",
                email=student_user.email,
                department="Computer Science",
                semester=1,
                parent_email="warning-parent@example.test"
            )
            faculty_user = User(
                username="warning-faculty",
                email="warning-faculty@example.test",
                role="faculty",
                is_active=True
            )
            faculty_user.set_password("WarningFacultyPassword123!")
            admin = User(
                username="warning-admin",
                email="warning-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("WarningAdminPassword123!")
            db.session.add_all([student, faculty_user, admin])
            db.session.flush()
            faculty = Faculty(
                user_id=faculty_user.id,
                faculty_code="FAC-WARNING-1",
                full_name="Warning Faculty",
                email=faculty_user.email,
                department="Computer Science"
            )
            period = AcademicPeriod(
                academic_year="2025-26",
                semester=1,
                start_date=today - timedelta(days=30),
                end_date=today + timedelta(days=30),
                is_active=True
            )
            db.session.add_all([faculty, period])
            db.session.flush()
            course = Course(
                course_code="CSE-WARNING-1",
                course_name="Warning Course",
                faculty_id=faculty.id,
                semester=1,
                department="Computer Science",
                credits=3,
                category="core",
                is_active=True
            )
            db.session.add(course)
            db.session.flush()
            db.session.add(Enrollment(
                student_id=student.id,
                course_id=course.id,
                academic_year=period.academic_year
            ))
            observed_assessment = Assessment(
                course_id=course.id,
                title="Observed checkpoint",
                category="internal",
                max_marks=100,
                assessment_date=today - timedelta(days=5)
            )
            future_assessment = Assessment(
                course_id=course.id,
                title="Future assessment",
                category="final",
                max_marks=100,
                assessment_date=today + timedelta(days=5)
            )
            db.session.add_all([observed_assessment, future_assessment])
            db.session.flush()
            db.session.add_all([
                Mark(
                    student_id=student.id,
                    assessment_id=observed_assessment.id,
                    marks_obtained=30
                ),
                Mark(
                    student_id=student.id,
                    assessment_id=future_assessment.id,
                    marks_obtained=100
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=today - timedelta(days=4),
                    status="absent"
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=today - timedelta(days=3),
                    status="absent"
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=today - timedelta(days=2),
                    status="present"
                ),
                Attendance(
                    student_id=student.id,
                    course_id=course.id,
                    attendance_date=today + timedelta(days=1),
                    status="present"
                )
            ])
            db.session.commit()
            student_id = student.id
            faculty_username = faculty_user.username

        self.client.post(
            "/login",
            data={
                "username": "warning-admin",
                "password": "WarningAdminPassword123!"
            }
        )
        self.assertEqual(self.client.post("/admin/early-warnings/run").status_code, 302)
        with self.app.app_context():
            alert = AcademicAlert.query.filter_by(
                student_id=student_id,
                category="early_warning"
            ).one()
            alert_id = alert.id
            self.assertEqual(alert.severity, "critical")
            self.assertEqual(alert.details["average_assessment_percentage"], 30.0)
            self.assertEqual(alert.details["attendance_percentage"], 33.33)
            self.assertEqual(alert.details["failed_subject_count"], 1)

        self.assertEqual(self.client.post("/admin/early-warnings/run").status_code, 302)
        with self.app.app_context():
            self.assertEqual(
                AcademicAlert.query.filter_by(
                    student_id=student_id,
                    category="early_warning"
                ).count(),
                1
            )
            self.assertEqual(
                Notification.query.filter_by(
                    recipient_email="warning-parent@example.test",
                    notification_type="early_warning"
                ).count(),
                1
            )

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={
                "username": faculty_username,
                "password": "WarningFacultyPassword123!"
            }
        )
        self.assertEqual(self.client.get("/faculty/early-warnings").status_code, 200)
        support = self.client.post(
            f"/faculty/early-warnings/{alert_id}/support",
            data={
                "action_type": "mentoring",
                "notes": "Schedule a weekly academic mentoring meeting.",
                "follow_up_date": (today + timedelta(days=7)).isoformat()
            }
        )
        self.assertEqual(support.status_code, 302)
        with self.app.app_context():
            alert = db.session.get(AcademicAlert, alert_id)
            action = StudentSupportAction.query.filter_by(alert_id=alert_id).one()
            self.assertEqual(alert.status, "support_initiated")
            self.assertEqual(action.action_type, "mentoring")

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={
                "username": "test-student",
                "password": "ExistingStrongPassword42!"
            }
        )
        student_dashboard = self.client.get("/student/dashboard")
        self.assertIn(b"Academic support alert", student_dashboard.data)


class MachineLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "ml-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
            "MAIL_SERVER": None,
            "MAIL_DEFAULT_SENDER": None
        })
        self.app.instance_path = self.temp_dir.name
        self.client = self.app.test_client()
        with self.app.app_context():
            self.assertEqual(db.engine.url.drivername, "sqlite")
            db.create_all()
        seed_result = self.app.test_cli_runner().invoke(args=[
            "seed-demo-data",
            "--confirm",
            "--students", "80",
            "--faculty", "20",
            "--courses", "8"
        ])
        self.assertEqual(seed_result.exit_code, 0, seed_result.output)

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        self.temp_dir.cleanup()

    def test_grouped_model_training_and_checkpoint_predictions(self):
        from ml.features import build_training_dataset, extract_feature_snapshot
        from ml.predictions import run_predictions
        from ml.training import grouped_holdout_indices, train_and_compare

        with self.app.app_context():
            student = Student.query.filter_by(register_no="CSE2026-0001").one()
            period = AcademicPeriod.query.filter_by(semester=1).one()
            snapshot = extract_feature_snapshot(student, period, 25)
            self.assertEqual(snapshot["scheduled_assessments"], 1)
            self.assertEqual(snapshot["assessments_completed"], 1)
            observed_sessions = snapshot["attendance_sessions"]

            cutoff_date = period.start_date + timedelta(days=round(
                (period.end_date - period.start_date).days * 0.25
            ))
            cutoff_at = datetime.combine(cutoff_date, time.max)
            course = Course.query.filter_by(semester=1).one()
            first_mark = Mark.query.join(
                Assessment,
                Mark.assessment_id == Assessment.id
            ).filter(
                Mark.student_id == student.id,
                Assessment.course_id == course.id,
                Assessment.assessment_date == cutoff_date
            ).one()
            first_mark.recorded_at = cutoff_at + timedelta(seconds=1)
            first_mark.updated_at = cutoff_at + timedelta(seconds=1)
            db.session.add(Attendance(
                student_id=student.id,
                course_id=course.id,
                attendance_date=cutoff_date + timedelta(days=1),
                created_at=cutoff_at,
                updated_at=cutoff_at,
                status="present"
            ))
            db.session.commit()

            future_filtered = extract_feature_snapshot(student, period, 25)
            self.assertEqual(future_filtered["assessments_completed"], 0)
            self.assertEqual(future_filtered["attendance_sessions"], observed_sessions)

            dataset = build_training_dataset()
            train_indices, test_indices = grouped_holdout_indices(
                dataset.student_ids
            )
            train_students = set(dataset.student_ids[train_indices])
            test_students = set(dataset.student_ids[test_indices])
            self.assertFalse(train_students.intersection(test_students))

            compared = train_and_compare(self.app.instance_path)
            self.assertEqual(len(compared), 6)
            self.assertEqual(ModelVersion.query.count(), 6)
            self.assertEqual(ModelVersion.query.filter_by(
                task="risk_classification",
                is_active=True
            ).count(), 1)
            self.assertEqual(ModelVersion.query.filter_by(
                task="percentage_regression",
                is_active=True
            ).count(), 1)

            period.is_active = True
            db.session.commit()
            result = run_predictions(self.app.instance_path)
            self.assertGreater(result["created"], 0)
            predictions = PredictionHistory.query.filter_by(
                period_id=period.id
            ).all()
            self.assertTrue(predictions)
            self.assertTrue(predictions[0].explanation["top_factors"] is not None)
            self.assertIsNotNone(predictions[0].actual_final_percentage)
            self.assertEqual(
                run_predictions(self.app.instance_path)["created"],
                0
            )

            admin = User(
                username="ml-admin",
                email="ml-admin@example.test",
                role="admin",
                is_active=True
            )
            admin.set_password("ModelAdminPassword123!")
            db.session.add(admin)
            db.session.commit()
            student_user = db.session.get(User, student.user_id)
            student_user.must_change_password = False
            student_user.set_password("ModelStudentPassword123!")
            db.session.commit()
            student_username = student_user.username

        self.assertEqual(self.client.post(
            "/login",
            data={
                "username": "ml-admin",
                "password": "ModelAdminPassword123!"
            }
        ).status_code, 302)
        admin_page = self.client.get("/admin/model-comparison")
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn(b"Model comparison", admin_page.data)
        self.assertEqual(
            self.client.get("/admin/analytics/academic-risk").status_code,
            200
        )
        self.assertEqual(self.client.get("/admin/audit-logs").status_code, 200)

        self.client.post("/logout")
        self.assertEqual(self.client.post(
            "/login",
            data={
                "username": student_username,
                "password": "ModelStudentPassword123!"
            }
        ).status_code, 302)
        student_page = self.client.get("/student/dashboard")
        self.assertEqual(student_page.status_code, 200)
        self.assertIn(b"Academic checkpoint predictions", student_page.data)
        report = self.client.get("/student/report.pdf")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.mimetype, "application/pdf")
        self.assertTrue(report.data.startswith(b"%PDF"))
