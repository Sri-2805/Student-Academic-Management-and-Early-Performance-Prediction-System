"""add academic catalog metadata and faculty assignment history

Revision ID: c2f4a8d19b30
Revises: 86f0b5cd3a21
Create Date: 2026-12-15 10:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "c2f4a8d19b30"
down_revision = "86f0b5cd3a21"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("students", schema=None) as batch_op:
        batch_op.add_column(sa.Column("phone_number", sa.String(length=20)))
        batch_op.add_column(sa.Column("gender", sa.String(length=24)))
        batch_op.add_column(sa.Column("date_of_birth", sa.Date()))
        batch_op.add_column(sa.Column("admission_year", sa.Integer()))
        batch_op.add_column(sa.Column("academic_batch", sa.String(length=30)))
        batch_op.add_column(sa.Column("section", sa.String(length=10)))
        batch_op.add_column(sa.Column("profile_image_url", sa.String(length=255)))

    with op.batch_alter_table("faculty", schema=None) as batch_op:
        batch_op.add_column(sa.Column("phone_number", sa.String(length=20)))
        batch_op.add_column(sa.Column("designation", sa.String(length=60)))
        batch_op.add_column(sa.Column("specialization", sa.String(length=100)))
        batch_op.add_column(sa.Column("qualification", sa.String(length=120)))
        batch_op.add_column(sa.Column("experience_years", sa.Integer()))
        batch_op.create_check_constraint(
            "ck_faculty_experience_range",
            "experience_years IS NULL OR experience_years BETWEEN 0 AND 60"
        )

    with op.batch_alter_table("courses", schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            "course_type",
            sa.String(length=20),
            server_default=sa.text("'theory'"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "lecture_hours",
            sa.Integer(),
            server_default=sa.text("3"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "tutorial_hours",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "practical_hours",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "internal_max_marks",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("40"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "external_max_marks",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("60"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "total_max_marks",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("100"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "minimum_passing_marks",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("40"),
            nullable=False
        ))
        batch_op.create_check_constraint(
            "ck_course_type",
            "course_type IN ('theory', 'practical', 'laboratory', "
            "'project', 'elective', 'internship')"
        )
        batch_op.create_check_constraint(
            "ck_course_hours_nonnegative",
            "lecture_hours >= 0 AND tutorial_hours >= 0 AND practical_hours >= 0"
        )
        batch_op.create_check_constraint(
            "ck_course_assessment_regulations",
            "internal_max_marks >= 0 AND external_max_marks >= 0 AND "
            "total_max_marks > 0 AND minimum_passing_marks >= 0 AND "
            "minimum_passing_marks <= total_max_marks AND "
            "internal_max_marks + external_max_marks = total_max_marks"
        )

    with op.batch_alter_table("academic_periods", schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            "semester_name",
            sa.String(length=100),
            server_default=sa.text("'Academic Semester'"),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "examination_status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False
        ))
        batch_op.create_check_constraint(
            "ck_period_exam_status",
            "examination_status IN ('pending', 'scheduled', 'completed')"
        )

    op.create_table(
        "faculty_course_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("faculty_id", sa.Integer(), nullable=False),
        sa.Column("assigned_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "is_primary",
            sa.Boolean(),
            server_default=sa.text("1"),
            nullable=False
        ),
        sa.Column(
            "assigned_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False
        ),
        sa.Column("unassigned_at", sa.DateTime(), nullable=True),
        sa.Column("reason", sa.String(length=250), nullable=True),
        sa.CheckConstraint(
            "unassigned_at IS NULL OR unassigned_at >= assigned_at",
            name="ck_assignment_dates_ordered"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_id"],
            ["users.id"],
            ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["faculty_id"],
            ["faculty.id"],
            ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "course_id",
            "faculty_id",
            "assigned_at",
            name="uq_course_faculty_assignment_event"
        )
    )
    op.create_index(
        "ix_faculty_course_assignment_current",
        "faculty_course_assignments",
        ["course_id", "unassigned_at", "is_primary"]
    )
    op.create_index(
        "ix_faculty_course_assignment_faculty",
        "faculty_course_assignments",
        ["faculty_id", "unassigned_at"]
    )
    op.execute(sa.text(
        "INSERT INTO faculty_course_assignments "
        "(course_id, faculty_id, is_primary, assigned_at, reason) "
        "SELECT id, faculty_id, 1, CURRENT_TIMESTAMP, "
        "'Initial primary faculty assignment' FROM courses"
    ))


def downgrade():
    op.drop_index(
        "ix_faculty_course_assignment_faculty",
        table_name="faculty_course_assignments"
    )
    op.drop_index(
        "ix_faculty_course_assignment_current",
        table_name="faculty_course_assignments"
    )
    op.drop_table("faculty_course_assignments")

    with op.batch_alter_table("academic_periods", schema=None) as batch_op:
        batch_op.drop_constraint("ck_period_exam_status", type_="check")
        batch_op.drop_column("examination_status")
        batch_op.drop_column("semester_name")

    with op.batch_alter_table("courses", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_course_assessment_regulations",
            type_="check"
        )
        batch_op.drop_constraint("ck_course_hours_nonnegative", type_="check")
        batch_op.drop_constraint("ck_course_type", type_="check")
        batch_op.drop_column("minimum_passing_marks")
        batch_op.drop_column("total_max_marks")
        batch_op.drop_column("external_max_marks")
        batch_op.drop_column("internal_max_marks")
        batch_op.drop_column("practical_hours")
        batch_op.drop_column("tutorial_hours")
        batch_op.drop_column("lecture_hours")
        batch_op.drop_column("course_type")

    with op.batch_alter_table("faculty", schema=None) as batch_op:
        batch_op.drop_constraint("ck_faculty_experience_range", type_="check")
        batch_op.drop_column("experience_years")
        batch_op.drop_column("qualification")
        batch_op.drop_column("specialization")
        batch_op.drop_column("designation")
        batch_op.drop_column("phone_number")

    with op.batch_alter_table("students", schema=None) as batch_op:
        batch_op.drop_column("profile_image_url")
        batch_op.drop_column("section")
        batch_op.drop_column("academic_batch")
        batch_op.drop_column("admission_year")
        batch_op.drop_column("date_of_birth")
        batch_op.drop_column("gender")
        batch_op.drop_column("phone_number")
