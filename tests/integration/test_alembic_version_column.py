"""Opt-in PostgreSQL regression coverage for Alembic's revision column."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

from sqlalchemy import create_engine, text

from app.config import get_database_url


ENABLED = os.getenv("RUN_POSTGRES_MIGRATION_INTEGRATION") == "1"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    ENABLED,
    "Set RUN_POSTGRES_MIGRATION_INTEGRATION=1 to run isolated PostgreSQL migration checks.",
)
class AlembicVersionColumnIntegrationTests(unittest.TestCase):
    def test_fresh_and_existing_postgresql_schemas_upgrade_to_head(self) -> None:
        engine = create_engine(get_database_url())
        fresh_schema = f"paysplit_mig_{uuid4().hex}"
        existing_schema = f"paysplit_mig_{uuid4().hex}"
        try:
            with engine.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{fresh_schema}"'))
                connection.execute(text(f'CREATE SCHEMA "{existing_schema}"'))

            self._upgrade(fresh_schema, "head")
            self._assert_head_and_column_length(engine, fresh_schema)

            self._upgrade(existing_schema, "0007_salary_scheduling")
            with engine.begin() as connection:
                connection.execute(text(f'SET search_path TO "{existing_schema}"'))
                current_revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
                self.assertEqual(current_revision, "0007_salary_scheduling")
                connection.execute(
                    text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(32)")
                )

            self._upgrade(existing_schema, "head")
            self._assert_head_and_column_length(engine, existing_schema)
        finally:
            with engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{fresh_schema}" CASCADE'))
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{existing_schema}" CASCADE'))
            engine.dispose()

    def _upgrade(self, schema: str, revision: str) -> None:
        environment = os.environ.copy()
        environment["PGOPTIONS"] = f"-c search_path={schema}"
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Alembic upgrade to {revision} failed; output suppressed to protect credentials.",
        )

    def _assert_head_and_column_length(self, engine, schema: str) -> None:
        with engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
            column_length = connection.scalar(
                text(
                    "SELECT character_maximum_length FROM information_schema.columns "
                    "WHERE table_schema = :schema AND table_name = 'alembic_version' "
                    "AND column_name = 'version_num'"
                ),
                {"schema": schema},
            )
        self.assertEqual(revision, "0012_fix_ledger_balance_trigger")
        self.assertEqual(column_length, 255)


if __name__ == "__main__":
    unittest.main()
