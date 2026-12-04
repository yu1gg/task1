import sqlite3

from app.models import EXPORT_ACTIVE, EXPORT_NOT_TERMINAL, EXPORT_QUEUE_INDEXES, EXPORT_RESULT, EXPORT_TERMINAL
from scripts.migrate_p5 import migrate


def test_export_queue_upgrade_preserves_legacy_rows_and_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE resume_export_tasks (
                id INTEGER PRIMARY KEY, status VARCHAR, expires_at DATETIME, archive_path VARCHAR
            );
            CREATE INDEX ix_resume_export_tasks_status ON resume_export_tasks (status);
            CREATE TABLE resume_export_items (id INTEGER PRIMARY KEY, file_path VARCHAR);
            CREATE TABLE usage_events (id INTEGER PRIMARY KEY, user_id INTEGER, event_type VARCHAR, created_at DATETIME);
            INSERT INTO resume_export_tasks VALUES (17, 'completed', '2027-01-01', 'existing.zip');
            INSERT INTO resume_export_items VALUES (19, 'existing.docx');
            INSERT INTO usage_events VALUES (31, 2, 'resume_export', '2026-11-20');
        """)

    backup = migrate(path)
    assert backup.is_file()
    with sqlite3.connect(backup) as db:
        assert 'cleanup_after' not in {row[1] for row in db.execute('PRAGMA table_info(resume_export_tasks)')}
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT id, archive_path, cleanup_after FROM resume_export_tasks').fetchone() == (17, 'existing.zip', None)
        assert db.execute('SELECT * FROM resume_export_items').fetchone() == (19, 'existing.docx')
        assert db.execute('SELECT id FROM usage_events').fetchone() == (31,)
        assert db.execute('SELECT COUNT(*) FROM resume_export_lease').fetchone() == (0,)
        indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {index.name for index in EXPORT_QUEUE_INDEXES} <= indexes
        for query, index in (
            (f"SELECT id FROM resume_export_tasks WHERE {EXPORT_ACTIVE} ORDER BY id LIMIT 1", 'ix_export_active'),
            (f"""SELECT id FROM resume_export_tasks WHERE {EXPORT_NOT_TERMINAL}
                AND expires_at <= ? ORDER BY expires_at LIMIT 16""", 'ix_export_expiry'),
            (f"""SELECT id FROM resume_export_tasks WHERE {EXPORT_TERMINAL}
                AND cleanup_after <= ? ORDER BY cleanup_after LIMIT 16""", 'ix_export_cleanup'),
            (f"""SELECT id FROM resume_export_tasks WHERE {EXPORT_TERMINAL}
                AND cleanup_after IS NULL ORDER BY cleanup_after, id LIMIT 16""", 'ix_export_cleanup'),
            (f"""SELECT id FROM resume_export_tasks WHERE {EXPORT_RESULT}
                AND (expires_at, id) > (?, 0) ORDER BY expires_at, id LIMIT 16""", 'ix_export_result_expiry'),
        ):
            parameters = ('2026-12-01',) if '?' in query else ()
            plan = db.execute('EXPLAIN QUERY PLAN ' + query, parameters).fetchall()
            assert any(index in row[3] for row in plan), plan
            assert all('TEMP B-TREE' not in row[3] for row in plan), plan
    assert migrate(path) is None


def test_upgrade_before_export_tables_adds_existing_usage_index(tmp_path):
    path = tmp_path / 'pre_export.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE usage_events (id INTEGER PRIMARY KEY, user_id INTEGER, event_type VARCHAR, created_at DATETIME)')

    assert migrate(path).is_file()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'ix_usage_event_user_type_created'").fetchone()
    assert migrate(path) is None


def test_startup_refuses_legacy_schema_before_writing_tables(monkeypatch, tmp_path):
    import pytest
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine

    from app import db
    from app.config import settings
    from app.main import create_app

    path = tmp_path / "pre-p5.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE resume_export_tasks (id INTEGER PRIMARY KEY)")
        before = connection.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    try:
        with pytest.raises(RuntimeError, match="scripts.migrate_p5"):
            with TestClient(create_app()):
                pytest.fail("legacy startup unexpectedly succeeded")
    finally:
        engine.dispose()
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT type, name, sql FROM sqlite_master").fetchall() == before
