from datetime import datetime, timedelta
import zipfile
import pytest
from sqlalchemy import select
from app.db import SessionLocal
from app.models import User, Job, Company, ResumeExportTask, ResumeExportItem, StudentProfile
from app.services.resume_exports import snapshot_student, resolve_export_file
from app.services.resume_export_worker import ResumeExportWorker

class LLM:
    def chat_json(self, *args):
        return {'summary': True}

def seed(count=2):
    with SessionLocal() as db:
        teacher = User(username='teacher', password_hash='x', real_name='老师', role='teacher')
        db.add(teacher)
        db.flush()
        company = Company(name='Co', created_by=teacher.id)
        db.add(company)
        db.flush()
        job = Job(company_id=company.id, title='Engineer', created_by=teacher.id)
        db.add(job)
        db.flush()
        task = ResumeExportTask(teacher_id=teacher.id, job_id=job.id, request_key='test', expires_at=datetime.utcnow()+timedelta(hours=24), job_snapshot=dict(title='工程师', description='', requirements='', skills=[]))
        db.add(task)
        db.flush()
        for i in range(count):
            user = User(username=f's{i}', password_hash='x', real_name=f'=学生{i}')
            db.add(user)
            db.flush()
            profile = StudentProfile(user_id=user.id, summary='真实资料', phone='123', email='x@y', share_contacts=True, contact_revision=1)
            db.add(profile)
            db.flush()
            db.add(ResumeExportItem(task_id=task.id, student_id=user.id, snapshot_json=snapshot_student(user, profile)))
        db.commit()
        return task.id

def test_worker_generates_and_packages(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed()
    worker = ResumeExportWorker(llm=LLM())
    assert worker.run_once()
    assert worker.run_once()
    assert worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'completed'
        with zipfile.ZipFile(resolve_export_file(task.archive_path)) as archive:
            assert len(archive.namelist()) == 3
            text = archive.read('manifest.csv').decode('utf-8-sig')
            assert "'=学生" in text
            assert '123' not in text
    assert not worker.run_once()

def test_revocation_and_expiry_remove_files(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    worker.run_once()
    with SessionLocal() as db:
        profile = db.scalar(select(StudentProfile))
        profile.share_contacts = False
        db.commit()
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'invalidated'
        assert not db.scalar(select(ResumeExportItem)).file_path
        assert 'contact' not in db.scalar(select(ResumeExportItem)).snapshot_json
    assert not list(tmp_path.rglob('*.docx'))

def test_failure_is_finite_and_recovery_keeps_success(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    def fail(*args):
        raise RuntimeError('secret')
    monkeypatch.setattr('app.services.resume_export_worker.generate_resume', fail)
    worker.run_once()
    worker.run_once()
    assert not worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'failed' and task.archive_path is None
        assert 'secret' not in db.scalar(select(ResumeExportItem)).error_message


def test_worker_marks_invalid_legacy_snapshot_as_permanent(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        item.snapshot_json = dict(item.snapshot_json, profile=dict(item.snapshot_json['profile'], summary='  '))
        db.commit()

    class UnexpectedProvider:
        def chat_json(self, *args):
            pytest.fail('invalid snapshot must be rejected before calling the provider')

    worker = ResumeExportWorker(llm=UnexpectedProvider())
    assert worker.run_once()
    assert worker.run_once()
    assert not worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        item = db.scalar(select(ResumeExportItem))
        assert task.status == 'failed' and task.archive_path is None
        assert '重新创建' in task.error_message
        assert item.status == 'source_failed' and '重新创建' in item.error_message


def test_worker_marks_invalid_consented_contact_as_permanent(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    with SessionLocal() as db:
        profile = db.scalar(select(StudentProfile))
        profile.phone = 'private\x0bvalue'
        item = db.scalar(select(ResumeExportItem))
        item.snapshot_json = dict(item.snapshot_json, contact=dict(item.snapshot_json['contact'], phone=profile.phone))
        db.commit()

    class UnexpectedProvider:
        def chat_json(self, *args):
            pytest.fail('invalid contact must be rejected before calling the provider')

    worker = ResumeExportWorker(llm=UnexpectedProvider())
    assert worker.run_once()
    assert worker.run_once()
    with SessionLocal() as db:
        assert db.get(ResumeExportTask, key).status == 'failed'
        item = db.scalar(select(ResumeExportItem))
        assert item.status == 'source_failed'
        assert '联系方式' in item.error_message and 'private' not in item.error_message



def test_recovery_reuses_success_and_expiry_scrubs(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(2)
    worker = ResumeExportWorker(llm=LLM())
    worker.run_once()
    with SessionLocal() as db:
        items = db.scalars(select(ResumeExportItem).order_by(ResumeExportItem.id)).all()
        preserved = items[0].file_path
        items[1].status = 'processing'
        db.commit()
    worker.recover()
    with SessionLocal() as db:
        items = db.scalars(select(ResumeExportItem).order_by(ResumeExportItem.id)).all()
        assert items[0].status == 'completed' and items[0].file_path == preserved
        assert items[1].status == 'pending'
        assert db.get(ResumeExportTask, key).status == 'queued'
    worker.run_once()
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        task.expires_at = datetime.utcnow()-timedelta(seconds=1)
        db.commit()
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'expired' and task.archive_path is None
        assert task.job_snapshot == {}
        assert all('profile' not in i.snapshot_json for i in db.scalars(select(ResumeExportItem)))
    assert not list(tmp_path.rglob('*.docx'))
    assert not list(tmp_path.rglob('*.zip'))

def test_revocation_during_generation_discards_result(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    class RevokingLLM:
        def chat_json(self, *args):
            with SessionLocal() as db:
                profile = db.scalar(select(StudentProfile))
                profile.share_contacts = False
                db.commit()
            return {'summary': True}
    worker = ResumeExportWorker(llm=RevokingLLM())
    worker.run_once()
    with SessionLocal() as db:
        assert db.get(ResumeExportTask, key).status == 'invalidated'
        assert not db.scalar(select(ResumeExportItem)).file_path
    assert not list(tmp_path.rglob('*.docx'))

def test_second_consumer_is_rejected_until_lease_is_released():
    first = ResumeExportWorker(llm=LLM())
    second = ResumeExportWorker(llm=LLM())
    first.start()
    try:
        with pytest.raises(RuntimeError):
            second.start()
    finally:
        first.stop()
    second.start()
    second.stop()


def test_lease_takeover_fences_stale_generation(monkeypatch, tmp_path):
    from app.models import ResumeExportLease, UsageEvent

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    successor = ResumeExportWorker(llm=LLM())

    class InterruptedLLM:
        def chat_json(self, *args):
            with SessionLocal() as db:
                db.get(ResumeExportLease, 1).expires_at = datetime.utcnow() - timedelta(seconds=1)
                db.commit()
            assert successor.run_once()
            return {'summary': True}

    first = ResumeExportWorker(llm=InterruptedLLM())
    assert first.run_once()
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        assert item.status == 'completed'
        assert resolve_export_file(item.file_path).exists()
        assert len(db.scalars(select(UsageEvent)).all()) == 1
    assert len(list(tmp_path.rglob('*.docx'))) == 1
    assert successor.run_once()
    with SessionLocal() as db:
        assert db.get(ResumeExportTask, key).status == 'completed'


def test_retention_retries_failed_cleanup_before_deleting_metadata(monkeypatch, tmp_path):
    from sqlalchemy import func
    from app.models import UsageEvent

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    worker = ResumeExportWorker(llm=LLM())
    key = seed(1)
    worker.run_once()
    with SessionLocal() as db:
        db.get(ResumeExportTask, key).expires_at = datetime.utcnow() - timedelta(days=31)
        retained = db.scalar(select(ResumeExportItem)).file_path
        db.commit()
    from app.services import resume_exports
    original = resume_exports.discard_file
    monkeypatch.setattr(resume_exports, 'discard_file', lambda path: path != retained and original(path))
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'expired'
        assert db.scalar(select(ResumeExportItem)).file_path == retained
        task.cleanup_after = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    monkeypatch.setattr(resume_exports, 'discard_file', original)
    worker.run_once()
    with SessionLocal() as db:
        assert db.get(ResumeExportTask, key) is None
        assert db.scalar(select(ResumeExportItem)) is None
        assert db.scalar(select(func.count()).select_from(UsageEvent)) == 1
    assert not resolve_export_file(retained).exists()

    from app.services.resume_export_queue import next_resume_export_task_id
    with SessionLocal() as db:
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        assert next_resume_export_task_id(db) > key


def test_expiry_changes_only_one_indexed_batch_per_iteration(monkeypatch, tmp_path):
    from sqlalchemy import func
    from app.services.resume_export_worker import TASK_BATCH

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    with SessionLocal() as db:
        source = db.get(ResumeExportTask, key)
        for number in range(TASK_BATCH + 2):
            db.add(ResumeExportTask(
                teacher_id=source.teacher_id, job_id=source.job_id, request_key=f'expiry-{number}',
                status='completed', expires_at=datetime.utcnow() - timedelta(hours=1),
            ))
        db.commit()
    worker = ResumeExportWorker(llm=LLM())
    assert worker.run_once()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ResumeExportTask)
                         .where(ResumeExportTask.status == 'expired')) == TASK_BATCH


def test_stale_owner_cannot_release_a_successor_lease():
    from app.models import ResumeExportLease

    first = ResumeExportWorker(llm=LLM())
    successor = ResumeExportWorker(llm=LLM())
    first_owner = first._acquire()
    with SessionLocal() as db:
        db.get(ResumeExportLease, 1).expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    successor_owner = successor._acquire()
    try:
        first._release(first_owner)
        with SessionLocal() as db:
            assert db.get(ResumeExportLease, 1).owner == successor_owner
        with pytest.raises(RuntimeError):
            first._acquire()
    finally:
        successor._release(successor_owner)


def test_lease_heartbeat_runs_during_resume_generation(monkeypatch, tmp_path):
    from threading import Event
    from time import monotonic

    from app.models import ResumeExportLease
    from app.services import resume_export_worker as module

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    monkeypatch.setattr(module, 'HEARTBEAT_INTERVAL', 0.01)
    seed(1)
    entered = Event()
    finish = Event()

    class WaitingLLM:
        def chat_json(self, *args):
            entered.set()
            finish.wait(5)
            return {'summary': True}

    worker = ResumeExportWorker(llm=WaitingLLM())
    worker.start()
    try:
        assert entered.wait(5)
        with SessionLocal() as db:
            first_expiry = db.get(ResumeExportLease, 1).expires_at
        deadline = monotonic() + 5
        while monotonic() < deadline:
            with SessionLocal() as db:
                if db.get(ResumeExportLease, 1).expires_at > first_expiry:
                    break
            finish.wait(0.02)
        else:
            pytest.fail('lease was not renewed while resume generation was in flight')
    finally:
        finish.set()
        worker.stop()


def test_completed_revocations_are_checked_on_scheduled_maintenance(monkeypatch, tmp_path):
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    assert worker.run_once()
    assert worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        archive = resolve_export_file(task.archive_path)
        db.scalar(select(StudentProfile)).share_contacts = False
        db.commit()
    assert not worker.run_once()
    assert archive.exists()
    worker._next_maintenance = 0
    worker.run_once()
    with SessionLocal() as db:
        assert db.get(ResumeExportTask, key).status == 'invalidated'
    assert not archive.exists()

@pytest.mark.parametrize('stage', ['generate', 'package', 'package_error'])
def test_terminal_status_wins_validation_race(monkeypatch, tmp_path, stage):
    from sqlalchemy import update
    from app.services import resume_export_worker as module

    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    if stage != 'generate':
        worker.run_once()
    operation = 'export_resume_docx' if stage == 'generate' else 'ZipFile'
    original = getattr(module, operation)

    def invalidate_during_work(*args, **kwargs):
        with SessionLocal() as other:
            other.execute(update(ResumeExportTask).where(ResumeExportTask.id == key).values(status='invalidated'))
            other.commit()
        if stage == 'package_error':
            raise OSError('missing')
        return original(*args, **kwargs)

    monkeypatch.setattr(module, operation, invalidate_during_work)
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        assert task.status == 'invalidated'
        assert task.archive_path is None
        if stage == 'generate':
            assert db.scalar(select(ResumeExportItem)).file_path is None
    assert not list(tmp_path.rglob('*.zip'))

def test_cleanup_retries_permission_denied(monkeypatch, tmp_path):
    from pathlib import Path
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    worker.run_once()
    with SessionLocal() as db:
        item = db.scalar(select(ResumeExportItem))
        retained = item.file_path
        db.get(ResumeExportTask, key).expires_at = datetime.utcnow()-timedelta(seconds=1)
        db.commit()
    original = Path.unlink
    denied = True
    def transient(self, *args, **kwargs):
        nonlocal denied
        if self.name == retained and denied:
            denied = False
            raise PermissionError('busy')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', transient)
    worker.run_once()
    with SessionLocal() as db:
        assert db.scalar(select(ResumeExportItem)).file_path == retained
        db.get(ResumeExportTask, key).cleanup_after = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    worker.run_once()
    with SessionLocal() as db:
        assert db.scalar(select(ResumeExportItem)).file_path is None
    assert not resolve_export_file(retained).exists()


def test_recover_only_removes_generated_unreferenced_files(monkeypatch, tmp_path):
    from uuid import uuid4
    from app.services.resume_exports import export_root
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    seed(1)
    worker = ResumeExportWorker(llm=LLM())
    worker.run_once()
    root = export_root()
    garbage = [root/(uuid4().hex+suffix) for suffix in ('.docx', '.zip', '.docx.tmp', '.zip.tmp')]
    for path in garbage:
        path.write_bytes(b'orphan')
    manual = root/'manual.docx'
    manual.write_bytes(b'keep')
    with SessionLocal() as db:
        referenced = resolve_export_file(db.scalar(select(ResumeExportItem)).file_path)
    worker.recover()
    assert all(not p.exists() for p in garbage)
    assert manual.exists() and referenced.exists()


def test_filename_has_portable_byte_length():
    from app.services.resume_export_worker import safe_filename
    value = safe_filename('学'*64, 123456, '岗'*120)
    assert len(value.encode('utf-8')) < 200

def test_old_archive_cleanup_retries_without_restart(monkeypatch, tmp_path):
    from pathlib import Path
    monkeypatch.setattr('app.config.settings.data_dir', tmp_path)
    key = seed(1)
    worker = ResumeExportWorker(llm=LLM())
    worker.run_once()
    worker.run_once()
    with SessionLocal() as db:
        task = db.get(ResumeExportTask, key)
        old = task.archive_path
        task.status = 'queued'
        db.commit()
    original = Path.unlink
    denied = True
    def transient(self, *args, **kwargs):
        nonlocal denied
        if self.name == old and denied:
            denied = False
            raise PermissionError('busy')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', transient)
    worker.run_once()
    with SessionLocal() as db:
        new = db.get(ResumeExportTask, key).archive_path
        document = db.scalar(select(ResumeExportItem)).file_path
    assert new != old
    assert resolve_export_file(old).exists()
    worker._next_maintenance = 0
    worker.run_once()
    assert not resolve_export_file(old).exists()
    assert resolve_export_file(new).exists()
    assert resolve_export_file(document).exists()
