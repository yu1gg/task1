from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Interview, InterviewTurn, User
from tests.helpers import login, make_student


def seed(client, monkeypatch, tmp_path, *, old=False, status="completed"):
    make_student(client)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    root = tmp_path / "interview_audio"
    root.mkdir()
    media = root / (uuid4().hex + ".mp3")
    media.write_bytes(b"synthetic media")
    with SessionLocal() as db:
        owner = db.scalar(select(User.id))
        started_at = datetime.now(timezone.utc).replace(tzinfo=None)
        if old:
            started_at -= timedelta(days=31)
        item = Interview(student_id=owner, status=status, started_at=started_at,
                         report_json={"private": "report"}, context_json={"private": "profile"})
        db.add(item)
        db.flush()
        turn = InterviewTurn(interview_id=item.id, question="private question", question_audio_path=media.name)
        db.add(turn)
        db.commit()
        return item.id, turn.id, media


def delete_interview(client, iid):
    page = client.get("/interviews")
    token = re.search(r'name="delete_token" value="([^"]+)"', page.text)
    return client.post(
        f"/interviews/{iid}/delete", data={"delete_token": token.group(1) if token else "wrong"},
        follow_redirects=False,
    )


def test_expired_interview_is_hidden_before_cleanup(client, monkeypatch, tmp_path):
    iid, tid, media = seed(client, monkeypatch, tmp_path, old=True)
    assert f'href="/interviews/{iid}"' not in client.get("/interviews").text
    for endpoint in ("status", "report", f"turns/{tid}/question-audio"):
        assert client.get(f"/interviews/{iid}/{endpoint}").status_code == 404

    from app.services.interview_retention import InterviewRetention
    retention = InterviewRetention()
    try:
        retention.sweep()
    finally:
        retention.close()
    assert not media.exists()
    with SessionLocal() as db:
        assert db.get(Interview, iid) is None
        assert db.scalar(select(InterviewTurn)) is None


def test_owner_can_delete_and_interview_id_is_not_reused(client, monkeypatch, tmp_path):
    iid, _, media = seed(client, monkeypatch, tmp_path)
    make_student(client, username="other_student")
    with SessionLocal() as db:
        other = db.scalar(select(User.id).where(User.username == "other_student"))
        db.add(Interview(student_id=other))
        db.commit()
    assert delete_interview(client, iid).status_code == 404
    assert media.exists()
    login(client)
    assert client.post(f"/interviews/{iid}/delete", follow_redirects=False).status_code == 403
    assert delete_interview(client, iid).status_code == 303
    assert not media.exists()
    assert client.get(f"/interviews/{iid}/status").status_code == 404
    from app.services.interview_retention import allocate_interview_id
    with SessionLocal() as db:
        assert allocate_interview_id(db) > iid


@pytest.mark.parametrize("status", ["report_busy", "in_progress"])
def test_deletion_defers_while_worker_is_using_record(client, monkeypatch, tmp_path, status):
    iid, tid, media = seed(client, monkeypatch, tmp_path, status=status)
    if status == "in_progress":
        with SessionLocal() as db:
            db.get(InterviewTurn, tid).status = "processing"
            db.commit()
    assert delete_interview(client, iid).status_code == 409
    assert media.exists()


def test_failed_file_removal_hides_and_scrubs_record_until_retry(client, monkeypatch, tmp_path):
    iid, _, media = seed(client, monkeypatch, tmp_path)
    from app.services import interview_retention
    original = interview_retention.unlink_media
    monkeypatch.setattr(interview_retention, "unlink_media", lambda name: False)
    assert delete_interview(client, iid).status_code == 303
    assert client.get(f"/interviews/{iid}/status").status_code == 404
    with SessionLocal() as db:
        item = db.get(Interview, iid)
        assert item.status == "deleting" and item.context_json == {} and item.report_json is None
        assert db.scalar(select(InterviewTurn)).question == ""
    monkeypatch.setattr(interview_retention, "unlink_media", original)
    retention = interview_retention.InterviewRetention()
    try:
        retention.sweep()
    finally:
        retention.close()
    assert not media.exists()
    with SessionLocal() as db:
        assert db.get(Interview, iid) is None


def test_orphan_cleanup_respects_age_and_references(client, monkeypatch, tmp_path, caplog):
    import os
    import time
    from types import SimpleNamespace
    from app.services import interview_retention

    _, _, referenced = seed(client, monkeypatch, tmp_path)
    orphan = referenced.parent / (uuid4().hex + ".wav.part")
    recent = referenced.parent / (uuid4().hex + ".mp3")
    lookalike = referenced.parent / (uuid4().hex + ".wavxpart")
    for path in (orphan, recent, lookalike):
        path.write_bytes(b"temporary")
    old = time.time() - 90000
    for path in (orphan, referenced, lookalike):
        os.utime(path, (old, old))
    monkeypatch.setattr(interview_retention, "disk_usage", lambda path: SimpleNamespace(free=1))
    retention = interview_retention.InterviewRetention()
    try:
        retention.sweep()
    finally:
        retention.close()
    assert not orphan.exists()
    assert referenced.exists() and recent.exists() and lookalike.exists()
    assert "interview_media_low_disk" in caplog.text


def test_deleting_one_record_keeps_media_referenced_by_another(client, monkeypatch, tmp_path):
    iid, _, media = seed(client, monkeypatch, tmp_path)
    with SessionLocal() as db:
        owner = db.scalar(select(User.id))
        item = Interview(student_id=owner)
        db.add(item)
        db.flush()
        db.add(InterviewTurn(interview_id=item.id, question="other", question_audio_path=media.name))
        db.commit()
        second_id = item.id
    assert delete_interview(client, iid).status_code == 303
    assert media.exists()
    assert delete_interview(client, second_id).status_code == 303
    assert not media.exists()


def test_worker_does_not_start_expired_interview_and_cleans_on_startup(client, monkeypatch, tmp_path):
    from threading import Event
    from app.services.interview_retention import InterviewRetention
    from app.services.interview_worker import InterviewWorker

    iid, _, media = seed(client, monkeypatch, tmp_path, old=True, status="preparing")
    worker = InterviewWorker(llm=object(), speech=object())
    assert worker.run_once() is False

    completed = Event()
    sweep = InterviewRetention.sweep

    def observe(self):
        sweep(self)
        completed.set()

    monkeypatch.setattr(InterviewRetention, "sweep", observe)
    worker.start()
    try:
        assert completed.wait(5)
    finally:
        worker.stop()
    assert not media.exists()
    with SessionLocal() as db:
        assert db.get(Interview, iid) is None


def test_in_flight_playback_defers_media_unlink(client, monkeypatch, tmp_path):
    from app.services.interview_retention import InterviewRetention, media_reader

    iid, tid, media = seed(client, monkeypatch, tmp_path)
    audio_url = f"/interviews/{iid}/turns/{tid}/question-audio"
    ranged = client.get(audio_url, headers={"Range": "bytes=0-3"})
    assert ranged.status_code == 206 and ranged.content == b"synt"
    with media_reader(media.resolve()) as available:
        assert available and delete_interview(client, iid).status_code == 303
        assert media.exists()
        assert client.get(audio_url).status_code == 404
    retention = InterviewRetention()
    try:
        retention.sweep()
    finally:
        retention.close()
    assert not media.exists()
