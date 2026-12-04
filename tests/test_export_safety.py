import csv
from datetime import datetime, timedelta
from io import StringIO
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import ResumeExportItem, ResumeExportTask
from app.services.resume_export_worker import ResumeExportWorker
from app.services.resume_exports import cleanup_task_files, resolve_export_file
from app.services.usage_csv import safe_cell
from tests.test_resume_export_routes import create_export, setup_export
from tests.test_resume_export_worker import LLM, seed


@pytest.mark.parametrize(("text", "expected"), [
    ("\ufeff=1+1", "'=1+1"),
    ("\u2066\u200b+2", "'+2"),
    ("\u202e@x", "'@x"),
    ("\x00-1", "'-1"),
    ("＝1+1", "'＝1+1"),
    ("\t普通文字", "'\t普通文字"),
    (" \n普通文字", "' \n普通文字"),
    ("普\u200b通", "普通"),
    (0, "0"),
])
def test_csv_cells_strip_invisible_prefixes_before_formula_check(text, expected):
    assert safe_cell(text) == expected


def test_worker_sanitizes_zip_manifest_and_legacy_archive_member(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.data_dir", tmp_path)
    task_id = seed(1)
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        item.snapshot_json = dict(item.snapshot_json, user={
            "id": item.student_id, "real_name": "\ufeff\u202e=虚构学生",
        })
        db.commit()
    worker = ResumeExportWorker(llm=LLM())
    assert worker.run_once()
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        assert "\u202e" not in item.filename and "\ufeff" not in item.filename
        item.filename = "旧\u202e\ufeff名字.docx"
        db.commit()
    assert worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, task_id)
        with ZipFile(resolve_export_file(task.archive_path)) as archive:
            assert "旧名字.docx" in archive.namelist()
            rows = list(csv.reader(StringIO(archive.read("manifest.csv").decode("utf-8-sig"))))
            assert rows[1][1] == "'=虚构学生"


@pytest.mark.parametrize("status", ["expired", "invalidated"])
def test_expired_and_revoked_snapshots_erase_names_and_filenames_even_if_deletion_fails(
    monkeypatch, tmp_path, status,
):
    monkeypatch.setattr("app.config.settings.data_dir", tmp_path)
    task_id = seed(1)
    monkeypatch.setattr("app.services.resume_exports.discard_file", lambda name: not name)
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, task_id)
        task.status = status
        if status == "expired":
            task.expires_at = datetime.utcnow() - timedelta(seconds=1)
        item = db.scalar(select(ResumeExportItem))
        item.filename = "student-name.docx"
        item.file_path = "opaque-item.docx"
        task.archive_path = "opaque-archive.zip"
        cleanup_task_files(db, task)
        db.commit()

    with SessionLocal() as db:
        task = db.get(ResumeExportTask, task_id)
        item = db.scalar(select(ResumeExportItem))
        assert item.snapshot_json == {"user": {"id": item.student_id}}
        assert item.filename is None
        assert item.file_path == "opaque-item.docx"
        assert task.archive_path == "opaque-archive.zip"
        assert task.job_snapshot == {}


def test_status_scrubs_names_from_preexisting_expired_task(client):
    job_id, student_id = setup_export(client)
    location = create_export(client, job_id, student_id).headers["location"]
    with SessionLocal() as db:
        task = db.scalar(select(ResumeExportTask))
        item = db.scalar(select(ResumeExportItem))
        task.status = "expired"
        item.filename = "old-student-name.docx"
        db.commit()

    response = client.get(location + "/status")
    assert response.status_code == 200 and response.json()["items"][0]["name"] == ""
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        assert item.snapshot_json == {"user": {"id": student_id}}
        assert item.filename is None
