import sqlite3

import pytest


def test_snapshot_includes_committed_wal_and_private_files(tmp_path):
    from scripts.backup_deployment import backup

    source = tmp_path / "data"
    source.mkdir()
    for directory in ("interview_audio", "resume_exports", "local-ai"):
        (source / directory).mkdir()
        (source / directory / "file").write_bytes(directory.encode())
    target = tmp_path / "snapshot"

    with sqlite3.connect(source / "app.db") as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE example (name text)")
        connection.execute("INSERT INTO example VALUES ('committed')")
        connection.commit()
        backup(source, target)

    with sqlite3.connect(target / "app.db") as connection:
        assert connection.execute("SELECT name FROM example").fetchall() == [("committed",)]
    assert (target / "interview_audio" / "file").read_bytes() == b"interview_audio"
    assert (target / "resume_exports" / "file").read_bytes() == b"resume_exports"
    assert (target / ".complete").is_file()
    assert not (target / "local-ai").exists()


def test_snapshot_leaves_existing_destination_and_source_intact(tmp_path):
    from scripts.backup_deployment import backup

    source = tmp_path / "data"
    source.mkdir()
    target = tmp_path / "existing"
    target.mkdir()
    (target / "keep").write_bytes(b"original")
    with sqlite3.connect(source / "app.db"):
        pass

    with pytest.raises(FileExistsError):
        backup(source, target)
    assert (target / "keep").read_bytes() == b"original"
    with pytest.raises(ValueError):
        backup(source, source / "nested")
    assert not (source / "nested").exists()


def test_snapshot_cleans_partial_destination_on_invalid_database(tmp_path):
    from scripts.backup_deployment import backup

    source = tmp_path / "data"
    source.mkdir()
    (source / "app.db").write_bytes(b"invalid SQLite data")
    target = tmp_path / "snapshot"

    with pytest.raises(sqlite3.DatabaseError):
        backup(source, target)
    assert not target.exists()
