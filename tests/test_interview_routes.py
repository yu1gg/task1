import subprocess
import wave

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Company, Interview, InterviewTurn, Job, Resume, StudentProfile, UsageEvent, User
from app.services.audio import check_tools
from app.services.interview_worker import InterviewWorker
from tests.helpers import make_student, make_teacher


def setup_job(client):
    make_student(client)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "stu1"))
        company = Company(name="面试测试企业", created_by=user.id)
        db.add(company)
        db.flush()
        job = Job(title="Python开发实习", description="开发接口", company_id=company.id, created_by=user.id)
        db.add(job)
        db.get(StudentProfile, user.id).summary = "学习Python"
        db.commit()
        return user.id, job.id


def test_interview_list_requires_student(client):
    assert client.get("/interviews", follow_redirects=False).status_code == 303
    make_teacher(client)
    assert client.get("/interviews").status_code == 403


@pytest.fixture
def waiting_turn(client, monkeypatch, tmp_path):
    uid, jid = setup_job(client)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as db:
        item = Interview(student_id=uid, job_id=jid, status="in_progress", context_json={"question_count": 1})
        db.add(item)
        db.flush()
        turn = InterviewTurn(interview_id=item.id, seq=1, question="介绍项目", status="waiting")
        db.add(turn)
        db.commit()
        return item.id, turn.id


def test_room_offers_supported_audio_extensions(client, waiting_turn):
    iid, _ = waiting_turn
    response = client.get(f"/interviews/{iid}")
    assert response.status_code == 200
    assert 'accept=".wav,.mp3,.m4a,.mp4,.webm,.ogg,.aac,.flac"' in response.text


@pytest.mark.parametrize("filename", ["recording.wma", "recording"])
def test_upload_rejects_unsupported_extension_before_queueing(client, waiting_turn, tmp_path, filename):
    iid, tid = waiting_turn
    response = client.post(
        f"/interviews/{iid}/turns/{tid}/answer", files={"file": (filename, b"audio bytes", "audio/wav")}
    )
    assert response.status_code == 415
    assert not (tmp_path / "interview_audio").exists()
    with SessionLocal() as db:
        turn = db.get(InterviewTurn, tid)
        assert turn.status == "waiting"
        assert turn.answer_audio_path is None


@pytest.mark.skipif(not check_tools(), reason="ffmpeg/ffprobe not installed")
@pytest.mark.parametrize(("suffix", "codec", "cover"), [
    ("wav", "pcm_s16le", False), ("mp3", "libmp3lame", False), ("mp3", "libmp3lame", True),
    ("m4a", "aac", False), ("mp4", "aac", False), ("webm", "libopus", False),
    ("ogg", "libopus", False), ("aac", "aac", False), ("flac", "flac", False),
])
def test_uploaded_audio_reaches_transcription_and_report(client, waiting_turn, tmp_path, suffix, codec, cover):
    iid, tid = waiting_turn
    source = tmp_path / f"answer.{suffix}"
    cover_args = (
        ["-f", "lavfi", "-i", "color=blue:s=32x32", "-map", "0:a", "-map", "1:v",
         "-frames:v", "1", "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
        if cover else []
    )
    subprocess.run(
        [settings.ffmpeg_path, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=0.3", *cover_args, "-c:a", codec, str(source)],
        check=True, capture_output=True, timeout=20,
    )

    class Speech:
        def transcribe(self, path):
            with wave.open(str(path), "rb") as audio:
                assert (audio.getnchannels(), audio.getframerate(), audio.getsampwidth()) == (1, 16000, 2)
                assert 0 < audio.getnframes() <= 16000
            return "语音转写结果"

    class LLM:
        def chat_json(self, system, user):
            if "仅生成报告文字" in system:
                return {"strengths": ["表达清晰"], "weaknesses": ["可增加细节"],
                        "suggestions": ["复述题目", "补充过程", "总结结果"]}
            return {"scores": dict(technical=80, logic=80, communication=80, job_fit=80), "feedback": "回答清晰"}

    response = client.post(
        f"/interviews/{iid}/turns/{tid}/answer",
        files={"file": (f"answer.{suffix.upper()}", source.read_bytes(), f"audio/{suffix}")},
    )
    assert response.status_code == 202
    worker = InterviewWorker(llm=LLM(), speech=Speech())
    assert worker.run_once()
    assert worker.run_once()
    report = client.get(f"/interviews/{iid}/report")
    assert report.status_code == 200
    assert "表达清晰" in report.text
    with SessionLocal() as db:
        turn = db.get(InterviewTurn, tid)
        assert turn.status == "completed"
        assert turn.answer_transcript == "语音转写结果"


def test_missing_configuration_cannot_create_fake_interview(client, monkeypatch):
    uid, jid = setup_job(client)
    from app.config import settings
    monkeypatch.setattr(settings, "siliconflow_api_key", "")
    response = client.post("/interviews", data={"job_id": jid, "round": "tech"})
    assert response.status_code == 503
    assert "配置" in response.text
    with SessionLocal() as db:
        assert db.scalars(select(Interview)).all() == []


def test_create_snapshot_and_forbid_other_owner(client, monkeypatch):
    uid, jid = setup_job(client)
    from app.routers import interview
    monkeypatch.setattr(interview, "readiness", lambda: {"llm": True, "speech": True, "media": True})
    monkeypatch.setattr(interview, "worker_ready", lambda request: True)
    response = client.post("/interviews", data={"job_id": jid, "round": "tech", "resume_id": ""}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        item = db.scalar(select(Interview))
        iid = item.id
        assert item.status == "preparing"
        assert item.context_json["profile"]["summary"] == "学习Python"
        assert item.context_json["resume_id"] is None
        db.get(StudentProfile, uid).summary = "后改的资料"
        db.commit()
    assert client.get(f"/interviews/{iid}/status").json()["status"] == "preparing"
    assert client.get(f"/interviews/{iid}/report").status_code == 409
    with SessionLocal() as db:
        other = User(username="other", real_name="其他人", role="student", password_hash="unused")
        db.add(other); db.flush()
        db.get(Interview, iid).student_id = other.id
        db.commit()
    for suffix in ("", "/status", "/report"):
        assert client.get(f"/interviews/{iid}{suffix}").status_code == 404



def test_create_interview_validates_supplied_resume_id(client, monkeypatch):
    uid, jid = setup_job(client)
    from app.routers import interview
    monkeypatch.setattr(interview, "readiness", lambda: {"llm": True, "speech": True, "media": True})
    monkeypatch.setattr(interview, "worker_ready", lambda request: True)
    with SessionLocal() as db:
        resume = Resume(student_id=uid, content_json={"name": "学生", "summary": "学习 Python"})
        db.add(resume)
        db.commit()
        resume_id = resume.id

    for invalid in ("0", "abc", str(2**63)):
        response = client.post("/interviews", data={"job_id": jid, "resume_id": invalid})
        assert response.status_code == 422
        assert response.json()["detail"] == "简历编号无效"

    response = client.post(
        "/interviews", data={"job_id": jid, "resume_id": str(resume_id)}, follow_redirects=False,
    )
    assert response.status_code == 303
    with SessionLocal() as db:
        item = db.scalar(select(Interview))
        assert item.context_json["resume_id"] == resume_id
        assert item.context_json["resume"]["summary"] == "学习 Python"


def test_upload_retry_private_audio(client, monkeypatch, tmp_path):
    uid, jid = setup_job(client)
    from app.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as db:
        item = Interview(student_id=uid, job_id=jid, status="in_progress", context_json={"question_count": 5})
        db.add(item); db.flush()
        turn = InterviewTurn(interview_id=item.id, seq=1, question="介绍项目")
        db.add(turn); db.commit()
        iid, tid = item.id, turn.id
    url = f"/interviews/{iid}/turns/{tid}"
    response = client.post(url + "/answer", files={"file": ("../attack.wav", b"audio-bytes", "audio/wav")})
    assert response.status_code == 202
    with SessionLocal() as db:
        turn = db.get(InterviewTurn, tid)
        assert turn.status == "queued" and "attack" not in turn.answer_audio_path
        original = turn.answer_audio_path
    assert client.post(url + "/answer", files={"file": ("other.wav", b"second", "audio/wav")}).status_code == 409
    status = client.get(f"/interviews/{iid}/status").json()
    assert "answer_audio_path" not in str(status)
    assert client.get(url + "/answer-audio").content == b"audio-bytes"
    with SessionLocal() as db:
        turn = db.get(InterviewTurn, tid); turn.status = "failed"; db.commit()
    assert client.post(url + "/retry").status_code == 202
    with SessionLocal() as db:
        assert db.get(InterviewTurn, tid).answer_audio_path == original
    assert client.post(url + "/retry").status_code == 409


def test_upload_limits_and_completed_turn_locked(client, monkeypatch, tmp_path):
    uid, jid = setup_job(client)
    from app.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as db:
        item=Interview(student_id=uid, job_id=jid, status="in_progress", context_json={"question_count":5})
        db.add(item); db.flush()
        turn=InterviewTurn(interview_id=item.id,seq=1,question="题目",status="waiting")
        db.add(turn); db.commit(); iid,tid=item.id,turn.id
    url=f"/interviews/{iid}/turns/{tid}/answer"
    assert client.post(url, files={"file": ("empty.wav",b"","audio/wav")}).status_code==422
    assert client.post(url, files={"file": ("large.wav",b"x"*(20*1024*1024+1),"audio/wav")}).status_code==413
    response = client.post(url, files={"file": ("limit.wav", b"x" * (20 * 1024 * 1024), "audio/wav")})
    assert response.status_code == 202
    with SessionLocal() as db:
        db.get(InterviewTurn,tid).status="completed"; db.commit()
    assert client.post(url, files={"file": ("new.wav",b"abc","audio/wav")}).status_code==409


def test_media_ownership_and_path_escape(client, monkeypatch, tmp_path):
    uid,jid=setup_job(client)
    from app.config import settings
    monkeypatch.setattr(settings,"data_dir",tmp_path)
    with SessionLocal() as db:
        other=User(username="owner2",real_name="他人",role="student",password_hash="unused")
        db.add(other);db.flush()
        item=Interview(student_id=other.id,job_id=jid,context_json={"question_count":5})
        db.add(item);db.flush()
        turn=InterviewTurn(interview_id=item.id,seq=1,question="题目",answer_audio_path="../outside.wav")
        db.add(turn);db.commit();iid,tid=item.id,turn.id
    for suffix in ("answer-audio","question-audio"):
        assert client.get(f"/interviews/{iid}/turns/{tid}/{suffix}").status_code==404
    assert client.post(f"/interviews/{iid}/turns/{tid}/retry").status_code==404
    with SessionLocal() as db:
        db.get(Interview,iid).student_id=uid;db.commit()
    assert client.get(f"/interviews/{iid}/turns/{tid}/answer-audio").status_code==404


def test_preparation_and_report_retry_only_accept_failed_states(client):
    uid,jid=setup_job(client)
    with SessionLocal() as db:
        item=Interview(student_id=uid,job_id=jid,status="setup_failed",context_json={"question_count":5},report_json={"error":"failed"})
        db.add(item);db.commit();iid=item.id
    assert client.post(f"/interviews/{iid}/retry").status_code==202
    assert client.post(f"/interviews/{iid}/retry").status_code==409
    with SessionLocal() as db:
        item=db.get(Interview,iid);item.status="report_failed";db.commit()
    assert client.post(f"/interviews/{iid}/retry").status_code==202
    with SessionLocal() as db:
        assert db.get(Interview,iid).status=="report_pending"


def test_missing_answer_cannot_retry_and_other_round_rejected(client):
    uid,jid=setup_job(client)
    assert client.post("/interviews",data={"job_id":jid,"round":"invalid"}).status_code==422
    with SessionLocal() as db:
        item=Interview(student_id=uid,job_id=jid,status="in_progress",context_json={"question_count":5})
        db.add(item);db.flush()
        turn=InterviewTurn(interview_id=item.id,seq=1,question="题目",status="failed",answer_audio_path="not-present.wav")
        db.add(turn);db.commit();iid,tid=item.id,turn.id
    assert client.post(f"/interviews/{iid}/turns/{tid}/retry").status_code==409


@pytest.mark.parametrize(("enabled", "message"), [(True, "暂未运行"), (False, "已停用")])
def test_unavailable_worker_does_not_consume_quota(client, monkeypatch, enabled, message):
    from app.routers import interview

    _, jid = setup_job(client)
    monkeypatch.setattr(settings, "interview_worker_enabled", enabled)
    monkeypatch.setattr(interview, "readiness", lambda: {"llm": True, "speech": True, "media": True})
    response = client.post("/interviews", data={"job_id": jid}, follow_redirects=False)
    assert response.status_code == 503
    assert message in response.text
    with SessionLocal() as db:
        assert db.scalar(select(Interview)) is None
        assert db.scalar(select(UsageEvent).where(UsageEvent.event_type == "quota_interview_daily")) is None


def test_retry_cap_survives_upload_replacement_and_separates_setup_and_report(client, waiting_turn):
    iid, tid = waiting_turn
    base = f"/interviews/{iid}"
    answer = base + f"/turns/{tid}"
    files = {"file": ("answer.mp3", b"audio", "audio/mpeg")}
    with SessionLocal() as db:
        db.add(UsageEvent(event_type="interview_answer_retry", payload_json={"interview_id": iid + 1, "turn_id": tid}))
        db.commit()
    assert client.post(answer + "/answer", files=files).status_code == 202
    for index in range(4):
        with SessionLocal() as db:
            db.get(InterviewTurn, tid).status = "failed"
            db.commit()
        response = (client.post(answer + "/answer", files=files) if index in (1, 3)
                    else client.post(answer + "/retry"))
        assert response.status_code == (202 if index < 3 else 409)
    assert client.get(base + "/status").json()["turns"][0]["can_retry"] is False
    for failure in ("setup_failed", "report_failed"):
        for index in range(4):
            with SessionLocal() as db:
                db.get(Interview, iid).status = failure
                db.commit()
            response = client.post(base + "/retry")
            assert response.status_code == (202 if index < 3 else 409)
        assert client.get(base + "/status").json()["can_retry"] is False


def test_invalid_recording_requires_replacement(client, waiting_turn, monkeypatch):
    iid, tid = waiting_turn
    url = f"/interviews/{iid}/turns/{tid}"
    files = {"file": ("answer.mp3", b"audio", "audio/mpeg")}
    monkeypatch.setattr("app.services.audio.check_tools", lambda: True)
    def cannot_decode(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "ffprobe")

    monkeypatch.setattr("app.services.audio.subprocess.run", cannot_decode)
    assert client.post(url + "/answer", files=files).status_code == 202
    assert InterviewWorker(llm=object(), speech=object()).run_once()
    state = client.get(f"/interviews/{iid}/status").json()["turns"][0]
    assert state["status"] == "invalid_audio"
    assert state["can_retry"] is False
    assert state["can_upload"] is True
    assert client.post(url + "/retry").status_code == 409
    assert client.post(url + "/answer", files=files).status_code == 202
