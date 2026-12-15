"""add mark recording times and flexible checkpoints

Revision ID: 86f0b5cd3a21
Revises: 0511f00829e7
Create Date: 2026-12-15 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "86f0b5cd3a21"
down_revision = "0511f00829e7"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("marks", schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            "recorded_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False
        ))
        batch_op.add_column(sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False
        ))

    with op.batch_alter_table("prediction_history", schema=None) as batch_op:
        batch_op.drop_constraint("ck_prediction_checkpoint", type_="check")
        batch_op.create_check_constraint(
            "ck_prediction_checkpoint",
            "(stage = 'early' AND checkpoint_percent BETWEEN 1 AND 33) OR "
            "(stage = 'mid' AND checkpoint_percent BETWEEN 34 AND 66) OR "
            "(stage = 'late' AND checkpoint_percent BETWEEN 67 AND 99)"
        )


def downgrade():
    with op.batch_alter_table("prediction_history", schema=None) as batch_op:
        batch_op.drop_constraint("ck_prediction_checkpoint", type_="check")
        batch_op.create_check_constraint(
            "ck_prediction_checkpoint",
            "(stage = 'early' AND checkpoint_percent = 25) OR "
            "(stage = 'mid' AND checkpoint_percent = 50) OR "
            "(stage = 'late' AND checkpoint_percent = 75)"
        )

    with op.batch_alter_table("marks", schema=None) as batch_op:
        batch_op.drop_column("updated_at")
        batch_op.drop_column("recorded_at")
