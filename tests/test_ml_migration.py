import importlib.util
from pathlib import Path
import unittest

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


MIGRATION_FILE = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "versions"
    / "86f0b5cd3a21_add_mark_recording_times_and_flexible_.py"
)


class CheckpointMigrationTests(unittest.TestCase):
    def test_checkpoint_migration_upgrades_and_downgrades_sqlite_schema(self):
        spec = importlib.util.spec_from_file_location(
            "checkpoint_migration",
            MIGRATION_FILE
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)

        engine = sa.create_engine("sqlite:///:memory:")
        metadata = sa.MetaData()
        sa.Table(
            "marks",
            metadata,
            sa.Column("id", sa.Integer, primary_key=True)
        )
        sa.Table(
            "prediction_history",
            metadata,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("stage", sa.String(12), nullable=False),
            sa.Column("checkpoint_percent", sa.Integer, nullable=False),
            sa.CheckConstraint(
                "(stage = 'early' AND checkpoint_percent = 25) OR "
                "(stage = 'mid' AND checkpoint_percent = 50) OR "
                "(stage = 'late' AND checkpoint_percent = 75)",
                name="ck_prediction_checkpoint"
            )
        )

        with engine.begin() as connection:
            metadata.create_all(connection)
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
            mark_columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("marks")
            }
            self.assertTrue({"recorded_at", "updated_at"}.issubset(mark_columns))
            upgraded_check = next(
                constraint["sqltext"]
                for constraint in sa.inspect(connection).get_check_constraints(
                    "prediction_history"
                )
                if constraint["name"] == "ck_prediction_checkpoint"
            )
            self.assertIn("BETWEEN 1 AND 33", upgraded_check)
            self.assertIn("BETWEEN 34 AND 66", upgraded_check)
            self.assertIn("BETWEEN 67 AND 99", upgraded_check)

            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
            downgraded_check = next(
                constraint["sqltext"]
                for constraint in sa.inspect(connection).get_check_constraints(
                    "prediction_history"
                )
                if constraint["name"] == "ck_prediction_checkpoint"
            )
            self.assertIn("checkpoint_percent = 25", downgraded_check)
            self.assertIn("checkpoint_percent = 50", downgraded_check)
            self.assertIn("checkpoint_percent = 75", downgraded_check)
            downgraded_columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("marks")
            }
            self.assertFalse({"recorded_at", "updated_at"} & downgraded_columns)


if __name__ == "__main__":
    unittest.main()
