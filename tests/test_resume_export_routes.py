from datetime import datetime, timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ResumeExportTask, ResumeExportItem, StudentProfile, UsageEvent, User
from tests.helpers import login, make_student, make_teacher
from tests.test_jobs import create_job


def setup_export(client):
    make_student(client)
    make_teacher(client)
    job_id = int(create_job(client).headers['location'].split('/')[-1])
    with SessionLocal() as db:
        student_id = db.scalar(select(User.id).where(User.role == 'student'))
        profile = db.get(StudentProfile, student_id)
        if profile is None:
            profile = StudentProfile(user_id=student_id)
            db.add(profile)
        profile.summary = '有真实项目经验'
        db.commit()
    return job_id, student_id


def create_export(client, job_id, student_id, key='a' * 32):
    return client.post(f'/teacher/jobs/{job_id}/resume-exports', data={
        'student_ids': [student_id], 'request_key': key,
    }, follow_redirects=False)


def test_create_idempotent_snapshot_and_status(client):
    job, student = setup_export(client)
    result = create_export(client, job, student)
    assert result.status_code == 303
    with SessionLocal() as db:
        db.get(StudentProfile, student).summary = '  '
        db.commit()
    assert create_export(client, job, student).headers['location'] == result.headers['location']
    status = client.get(result.headers['location'] + '/status').json()
    assert status['total'] == 1
    assert status['download_url'] is None
    assert status['items'][0]['name'] == '张三'
    assert client.get(result.headers['location']).status_code == 200
    with SessionLocal() as db:
        assert len(db.scalars(select(ResumeExportTask)).all()) == 1
        item = db.scalar(select(ResumeExportItem))
        assert item.snapshot_json['contact']['allowed'] is False
        assert item.snapshot_json['profile']['summary'] == '有真实项目经验'


def test_batch_rejects_empty_missing_and_invalid_sources_atomically(client):
    job, student = setup_export(client)
    make_student(client, username='empty', real_name='空白学生')
    make_student(client, username='missing', real_name='未建档学生')
    make_student(client, username='invalid', real_name='待修改学生')
    login(client, username='teacher1')
    with SessionLocal() as db:
        students = {user.username: user.id for user in db.scalars(select(User).where(User.role == 'student'))}
        for username, summary in [('empty', '  '), ('invalid', '甲' * 121)]:
            profile = db.get(StudentProfile, students[username])
            if profile is None:
                profile = StudentProfile(user_id=students[username])
                db.add(profile)
            profile.summary = summary
        profile = db.get(StudentProfile, students['missing'])
        if profile is not None:
            db.delete(profile)
        db.commit()
    response = client.post(f'/teacher/jobs/{job}/resume-exports', data={
        'student_ids': [student, students['empty'], students['missing'], students['invalid']],
        'request_key': 'b' * 32,
    }, follow_redirects=False)
    assert response.status_code == 422
    detail = response.json()['detail']
    assert all(name in detail for name in ('空白学生', '未建档学生', '待修改学生'))
    assert '完善' in detail and '精简' in detail
    with SessionLocal() as db:
        assert db.scalar(select(ResumeExportTask)) is None
        assert db.scalar(select(ResumeExportItem)) is None
        assert db.scalar(select(UsageEvent).where(UsageEvent.event_type == 'resume_export_create')) is None


def test_legacy_empty_snapshot_cannot_be_retried(client):
    job, student = setup_export(client)
    url = create_export(client, job, student).headers['location']
    with SessionLocal() as db:
        db.scalar(select(ResumeExportTask)).status = 'failed'
        item = db.scalar(select(ResumeExportItem))
        item.status = 'failed'
        item.error_message = '简历生成失败，请重试。'
        item.snapshot_json = dict(item.snapshot_json, profile=dict(item.snapshot_json['profile'], summary='  '))
        db.commit()
    result = client.get(url + '/status').json()
    assert result['completed'] == 1
    assert result['can_retry'] is False
    assert '重新创建' in result['items'][0]['error']
    response = client.post(url + '/retry')
    assert response.status_code == 409
    assert '重新创建' in response.json()['detail']


def test_batch_rejects_invalid_consented_contact(client):
    job, student = setup_export(client)
    with SessionLocal() as db:
        profile = db.get(StudentProfile, student)
        profile.share_contacts = True
        profile.phone = 'private\x0bvalue'
        db.commit()
    response = create_export(client, job, student)
    assert response.status_code == 422
    assert '联系方式' in response.json()['detail']
    assert 'private' not in response.text
    with SessionLocal() as db:
        assert db.scalar(select(ResumeExportTask)) is None


def test_retry_keeps_permanent_failure_and_requeues_transient_failure(client):
    job, student = setup_export(client)
    url = create_export(client, job, student).headers['location']
    with SessionLocal() as db:
        task = db.scalar(select(ResumeExportTask))
        task.status = 'failed'
        item = db.scalar(select(ResumeExportItem))
        item.status = 'failed'
        other = User(username='other', real_name='其他学生', password_hash='unused')
        db.add(other)
        db.flush()
        db.add(ResumeExportItem(
            task_id=task.id, student_id=other.id, status='source_failed',
            snapshot_json=item.snapshot_json, error_message='资料为空，请重新创建任务。',
        ))
        db.commit()
    assert client.get(url + '/status').json()['can_retry'] is True
    assert client.post(url + '/retry').status_code == 202
    with SessionLocal() as db:
        items = db.scalars(select(ResumeExportItem).order_by(ResumeExportItem.student_id)).all()
        assert [item.status for item in items] == ['pending', 'source_failed']
        assert '重新创建' in items[1].error_message


def test_retry_can_repackage_completed_items(client):
    job, student = setup_export(client)
    url = create_export(client, job, student).headers['location']
    with SessionLocal() as db:
        task = db.scalar(select(ResumeExportTask))
        task.status = 'failed'
        task.error_message = '压缩包生成失败，请重试。'
        db.scalar(select(ResumeExportItem)).status = 'completed'
        db.commit()
    assert client.get(url + '/status').json()['can_retry'] is True
    assert client.post(url + '/retry').status_code == 202
    with SessionLocal() as db:
        assert db.scalar(select(ResumeExportItem)).status == 'completed'


def test_missing_completed_document_cannot_be_retried(client, tmp_path, monkeypatch):
    from app.services.resume_export_worker import ResumeExportWorker

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    job, student = setup_export(client)
    url = create_export(client, job, student).headers['location']
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        item.status = 'completed'
        item.file_path = 'missing.docx'
        item.filename = 'resume.docx'
        db.commit()
    assert ResumeExportWorker(llm=object()).run_once()
    status = client.get(url + '/status').json()
    assert status['status'] == 'failed' and status['can_retry'] is False
    assert '重新创建' in status['error']
    response = client.post(url + '/retry')
    assert response.status_code == 409
    assert response.json()['detail'] == status['error']


def test_validation_and_key_reuse(client):
    job, student = setup_export(client)
    assert create_export(client, job, student, 'bad').status_code == 422
    assert create_export(client, job, student).status_code == 303
    other_job = int(create_job(client).headers['location'].split('/')[-1])
    assert create_export(client, other_job, student).status_code == 409


def test_ownership_expiry_and_retry(client):
    job, student = setup_export(client)
    url = create_export(client, job, student).headers['location']
    assert client.post(url + '/retry').status_code == 409
    with SessionLocal() as db:
        task = db.scalar(select(ResumeExportTask))
        task.status = 'failed'
        db.scalar(select(ResumeExportItem)).status = 'failed'
        db.commit()
    assert client.post(url + '/retry').status_code == 202
    assert client.post(url + '/retry').status_code == 409
    with SessionLocal() as db:
        db.scalar(select(ResumeExportTask)).expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    assert client.get(url + '/status').json()['status'] == 'expired'
    assert client.get(url + '/download').status_code == 409
    make_teacher(client, username='otherteacher')
    assert client.get(url + '/status').status_code == 404
    make_student(client, username='otherstudent')
    assert client.get(url + '/status').status_code == 403
    client.post('/logout')
    assert client.get(url + '/status', follow_redirects=False).status_code == 303


def test_contact_change_invalidates_and_cleans(client, tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    job, student = setup_export(client)
    with SessionLocal() as db:
        profile = db.get(StudentProfile, student)
        if profile is None:
            profile = StudentProfile(user_id=student)
            db.add(profile)
        profile.share_contacts = True
        profile.phone = '123456789'
        db.commit()
    url = create_export(client, job, student).headers['location']
    root = tmp_path / 'resume_exports'
    root.mkdir()
    archive = root / 'test.zip'
    archive.write_bytes(b'private')
    with SessionLocal() as db:
        task = db.scalar(select(ResumeExportTask))
        task.status, task.archive_path = 'completed', 'test.zip'
        db.scalar(select(ResumeExportItem)).status = 'completed'
        db.commit()
    result = client.get(url + '/download')
    assert result.status_code == 200
    assert result.headers['cache-control'] == 'no-store'
    assert 'archive_path' not in client.get(url + '/status').text
    with SessionLocal() as db:
        db.get(StudentProfile, student).contact_revision += 1
        db.commit()
    assert client.get(url + '/status').json()['status'] == 'invalidated'
    assert not archive.exists()
    assert client.post(url + '/retry').status_code == 409
    with SessionLocal() as db:
        assert 'contact' not in db.scalar(select(ResumeExportItem)).snapshot_json


def test_missing_provider_and_invalid_students(client, monkeypatch):
    from app.config import settings
    job, student = setup_export(client)
    monkeypatch.setattr(settings, 'deepseek_api_key', '')
    assert create_export(client, job, student).status_code == 503
    monkeypatch.setattr(settings, 'deepseek_api_key', 'test-key')
    assert create_export(client, job, 99999).status_code == 422
    response = client.post(f'/teacher/jobs/{job}/resume-exports', data={
        'student_ids': [student, student], 'request_key': 'b' * 32})
    assert response.status_code == 422
    response = client.post(f'/teacher/jobs/{job}/resume-exports', data={
        'student_ids': list(range(1, 12)), 'request_key': 'b' * 32})
    assert response.status_code == 422
