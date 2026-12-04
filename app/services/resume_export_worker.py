"""One durable export consumer, independent of the interview consumer."""
import csv
from datetime import datetime, timedelta
from io import BytesIO, StringIO
from itertools import islice
import logging
from os import scandir
import re
from stat import S_ISREG
import threading
from time import monotonic
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED
from sqlalchemy import delete, select, text, tuple_, update
from sqlalchemy.dialects.sqlite import insert
from app.db import SessionLocal
from app.models import (EXPORT_ACTIVE, EXPORT_NOT_TERMINAL, EXPORT_RESULT, EXPORT_TERMINAL,
                        ResumeExportTask, ResumeExportItem, ResumeExportLease, UsageEvent)
from app.schemas import ResumeContent
from app.services.export_safety import safe_archive_member, safe_cell, safe_filename
from app.services.llm import get_llm_client
from app.services.resume import ResumeSourceError, generate_resume
from app.services.resume_docx import export_resume_docx
from app.services.resume_exports import (export_root, resolve_export_file, contacts_current,
                                        cleanup_task_files, discard_file, snapshot_resume_inputs,
                                        snapshot_resume_contact, snapshot_error_message, SOURCE_FAILED, SOURCE_RECREATE,
                                        PACKAGE_FAILED, PACKAGE_INPUT_FAILED)

logger = logging.getLogger(__name__)
LEASE_TTL = timedelta(seconds=30)
HEARTBEAT_INTERVAL = 5
RETENTION = timedelta(days=30)
CLEANUP_RETRY = timedelta(seconds=5)
MAINTENANCE_INTERVAL = 60
TASK_BATCH = 16
ORPHAN_BATCH = 64
GENERATED_FILE = re.compile(r'[0-9a-f]{32}\.(?:docx|zip)(?:\.tmp)?')


class PackageInputError(Exception):
    """A completed resume can no longer be used as archive input."""


def atomic_file(data, suffix):
    export_root().mkdir(parents=True, exist_ok=True)
    name = uuid4().hex + suffix
    temporary = name + '.tmp'
    try:
        resolve_export_file(temporary).write_bytes(data)
        resolve_export_file(temporary).replace(resolve_export_file(name))
        return name
    finally:
        discard_file(temporary)


class ResumeExportWorker:
    def __init__(self, session_factory=SessionLocal, llm=None):
        self.sessions = session_factory
        self.llm = llm if llm is not None else get_llm_client()
        self._stop = threading.Event()
        self._thread = None
        self._lifecycle_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._next_maintenance = 0
        self._orphan_entries = None
        self._review_cursor = None

    def _acquire(self):
        owner = uuid4().hex
        with self.sessions() as db:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            now = datetime.utcnow()
            result = db.execute(insert(ResumeExportLease).values(
                id=1, owner=owner, expires_at=now + LEASE_TTL,
            ).on_conflict_do_update(
                index_elements=[ResumeExportLease.id],
                set_={'owner': owner, 'expires_at': now + LEASE_TTL},
                where=(ResumeExportLease.expires_at.is_(None) | (ResumeExportLease.expires_at <= now)),
            ))
            db.commit()
        if result.rowcount == 1:
            return owner
        raise RuntimeError('An export consumer already holds the database lease')

    def _release(self, owner):
        with self.sessions() as db:
            db.execute(update(ResumeExportLease).where(
                ResumeExportLease.id == 1, ResumeExportLease.owner == owner,
            ).values(owner=None, expires_at=None))
            db.commit()

    def _fence(self, db, owner):
        # Serialize ownership checks with takeover and keep the lock through
        # task mutations and file allocation/deletion.
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        lease = db.get(ResumeExportLease, 1)
        return lease is not None and lease.owner == owner and lease.expires_at > datetime.utcnow()

    def _heartbeat(self, owner, done):
        while not done.wait(HEARTBEAT_INTERVAL):
            try:
                with self.sessions() as db:
                    if not self._fence(db, owner):
                        logger.warning('resume_export_lease_lost')
                        self._stop.set()
                        return
                    db.get(ResumeExportLease, 1).expires_at = datetime.utcnow() + LEASE_TTL
                    db.commit()
            except Exception:
                logger.error('resume_export_heartbeat_failed')

    def _recover(self, owner):
        with self.sessions() as db:
            if not self._fence(db, owner):
                return
            db.execute(update(ResumeExportItem).where(ResumeExportItem.status == 'processing', ResumeExportItem.task_id.in_(select(ResumeExportTask.id).where(ResumeExportTask.status.in_(['queued', 'processing'])))).values(status='pending'))
            db.execute(update(ResumeExportTask).where(ResumeExportTask.status == 'processing').values(status='queued'))
            db.commit()

    def recover(self):
        with self._run_lock:
            owner = self._acquire()
            try:
                self._recover(owner)
                self._recover_orphans(owner)
            finally:
                self._close_orphan_entries()
                self._release(owner)

    def _close_orphan_entries(self):
        if self._orphan_entries is not None:
            self._orphan_entries.close()
            self._orphan_entries = None

    def _discard_unreferenced(self, db, name):
        task_ref = select(ResumeExportTask.id).where(ResumeExportTask.archive_path == name)
        item_ref = select(ResumeExportItem.id).where(ResumeExportItem.file_path == name)
        if not db.scalar(select(task_ref.exists() | item_ref.exists())):
            discard_file(name)

    def _recover_orphans(self, owner):
        with self.sessions() as db:
            if not self._fence(db, owner):
                return
            try:
                if self._orphan_entries is None:
                    self._orphan_entries = scandir(export_root())
                count = 0
                for count, entry in enumerate(islice(self._orphan_entries, ORPHAN_BATCH), 1):
                    if not GENERATED_FILE.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                        continue
                    self._discard_unreferenced(db, entry.name)
            except FileNotFoundError:
                self._close_orphan_entries()
            except OSError:
                self._close_orphan_entries()
                logger.warning('resume_export_orphan_scan_failed')
            else:
                if count < ORPHAN_BATCH:
                    self._close_orphan_entries()

    def start(self):
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                return
            owner = self._acquire()
            try:
                self._recover(owner)
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, args=(owner,), daemon=True, name='resume-export-worker')
                self._thread.start()
            except BaseException:
                self._release(owner)
                raise

    def stop(self):
        self._stop.set()
        if self._thread:
            if self._thread is threading.current_thread():
                raise RuntimeError('Export consumer cannot join itself')
            self._thread.join()

    def _loop(self, owner):
        heartbeat_done = threading.Event()
        heartbeat = threading.Thread(target=self._heartbeat, args=(owner, heartbeat_done),
                                     daemon=True, name='resume-export-heartbeat')
        try:
            heartbeat.start()
            logger.info('resume_export_consumer_started')
            while not self._stop.is_set():
                try:
                    with self._run_lock:
                        worked = self._run_once(owner)
                except Exception:
                    logger.error('resume_export_iteration_failed')
                    worked = False
                if not worked:
                    self._stop.wait(1)
        finally:
            heartbeat_done.set()
            if heartbeat.ident is not None:
                heartbeat.join()
            self._close_orphan_entries()
            self._release(owner)

    def _valid(self, db, task):
        if task is None or task.status in ('expired', 'invalidated'):
            return False
        if task.expires_at <= datetime.utcnow():
            task.status = 'expired'
        elif not contacts_current(db, task):
            task.status = 'invalidated'
        else:
            return True
        cleanup_task_files(db, task)
        return False

    def _event(self, db, task, status, student_id=None):
        db.add(UsageEvent(user_id=task.teacher_id, event_type='resume_export', payload_json={
            'task_id': task.id, 'student_id': student_id, 'status': status}))

    def run_once(self):
        with self._run_lock:
            owner = self._acquire()
            try:
                self._recover(owner)
                return self._run_once(owner)
            finally:
                self._close_orphan_entries()
                self._release(owner)

    def _cleanup_due(self, owner):
        now = datetime.utcnow()
        task_model = ResumeExportTask
        with self.sessions() as db:
            expiry = select(task_model.id).where(text(EXPORT_NOT_TERMINAL), task_model.expires_at <= now)
            terminal = select(task_model.id).where(text(EXPORT_TERMINAL))
            ids = db.scalars(expiry.order_by(task_model.expires_at).limit(TASK_BATCH)).all()
            ids.extend(db.scalars(terminal.where(task_model.cleanup_after.is_(None))
                                  .order_by(task_model.cleanup_after, task_model.id).limit(TASK_BATCH)))
            ids.extend(db.scalars(terminal.where(task_model.cleanup_after <= now)
                                  .order_by(task_model.cleanup_after).limit(TASK_BATCH)))
        if not ids:
            return False
        for task_id in ids:
            with self.sessions() as db:
                if not self._fence(db, owner):
                    break
                task = db.get(task_model, task_id)
                if task is None:
                    continue
                if task.status not in ('expired', 'invalidated'):
                    if task.expires_at > now:
                        continue
                    task.status = 'expired'
                cleanup_task_files(db, task)
                db.flush()
                remaining_file = select(ResumeExportItem.id).where(
                    ResumeExportItem.task_id == task.id, ResumeExportItem.file_path.is_not(None),
                )
                purge_at = task.expires_at + RETENTION
                if task.archive_path or db.scalar(select(remaining_file.exists())):
                    task.cleanup_after = now + CLEANUP_RETRY
                elif purge_at > now:
                    task.cleanup_after = purge_at
                else:
                    lease = db.get(ResumeExportLease, 1)
                    lease.last_task_id = max(lease.last_task_id, task.id)
                    db.execute(delete(ResumeExportItem).where(ResumeExportItem.task_id == task.id))
                    db.delete(task)
                db.commit()
        return True

    def _review_results(self, owner):
        now = datetime.utcnow()
        task_model = ResumeExportTask
        cursor = max(self._review_cursor or (now, 0), (now, 0))
        with self.sessions() as db:
            results = db.execute(select(task_model.expires_at, task_model.id).where(
                text(EXPORT_RESULT), tuple_(task_model.expires_at, task_model.id) > cursor,
            ).order_by(task_model.expires_at, task_model.id).limit(TASK_BATCH)).all()
        for _, task_id in results:
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(task_model, task_id)
                if task is not None and task.status in ('completed', 'partial', 'failed'):
                    self._valid(db, task)
                    db.commit()
        self._review_cursor = tuple(results[-1]) if len(results) == TASK_BATCH else None

    def _run_once(self, owner):
        cleaned = self._cleanup_due(owner)
        if monotonic() >= self._next_maintenance:
            self._next_maintenance = monotonic() + MAINTENANCE_INTERVAL
            self._recover_orphans(owner)
            self._review_results(owner)
        with self.sessions() as db:
            task_id = db.scalar(select(ResumeExportTask.id).where(text(EXPORT_ACTIVE))
                                .order_by(ResumeExportTask.id).limit(1))
        if task_id is None:
            return cleaned
        with self.sessions() as db:
            if not self._fence(db, owner):
                return False
            task = db.get(ResumeExportTask, task_id)
            if task is None or task.status not in ('queued', 'processing'):
                return True
            items = db.scalars(select(ResumeExportItem).where(ResumeExportItem.task_id == task_id)
                               .order_by(ResumeExportItem.id).limit(11)).all()
            if len(items) > 10 or not items:
                db.execute(update(ResumeExportTask).where(ResumeExportTask.id == task_id, ResumeExportTask.status.in_(['queued', 'processing'])).values(status='failed', error_message='批量任务必须包含1至10名学生。'))
                db.commit()
                return True
            if not self._valid(db, task):
                db.commit()
                return True
            # A previous iteration may have failed after claim and before adoption.
            item = next((item for item in items if item.status in ('pending', 'processing')), None)
            if item is not None:
                item.status = 'processing'
                task.status = 'processing'
                item_id, student_id = item.id, item.student_id
                snapshot, job_snapshot = item.snapshot_json, task.job_snapshot
                db.commit()
            else:
                db.rollback()
                item_id = None
        if item_id is not None:
            self._generate(owner, task_id, item_id, student_id, snapshot, job_snapshot)
        else:
            self._package(owner, task_id)
        return True

    def _generate(self, owner, task_id, item_id, student_id, snapshot, job_snapshot):
        path = None
        adopted = False
        try:
            user, profile, job = snapshot_resume_inputs(snapshot, job_snapshot)
            contact = snapshot_resume_contact(snapshot)
            content = generate_resume(user, profile, job, self.llm).model_dump()
            content.update(contact)
            content = ResumeContent.model_validate(content)
            document = export_resume_docx(content)
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(ResumeExportTask, task_id)
                if self._valid(db, task) and task.status in ('queued', 'processing'):
                    path = atomic_file(document, '.docx')
                    changed = bool(db.execute(update(ResumeExportItem).where(ResumeExportItem.id == item_id, ResumeExportItem.status == 'processing', ResumeExportItem.task_id.in_(select(ResumeExportTask.id).where(ResumeExportTask.status.in_(['queued', 'processing'])))).values(status='completed', file_path=path, filename=safe_filename(content.name, student_id, content.target_job), error_message=None)).rowcount)
                    if changed:
                        self._event(db, task, 'completed', student_id)
                else:
                    changed = False
                db.commit()
                adopted = changed
        except Exception as exc:
            logger.warning('resume_export_item_failed task_id=%s item_id=%s error_type=%s', task_id, item_id, type(exc).__name__)
            if isinstance(exc, ResumeSourceError):
                status, message = SOURCE_FAILED, snapshot_error_message(exc)
            else:
                status, message = 'failed', '简历生成失败，请重试。'
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(ResumeExportTask, task_id)
                if self._valid(db, task):
                    changed = db.execute(update(ResumeExportItem).where(ResumeExportItem.id == item_id, ResumeExportItem.status == 'processing', ResumeExportItem.task_id.in_(select(ResumeExportTask.id).where(ResumeExportTask.status.in_(['queued', 'processing'])))).values(status=status, error_message=message)).rowcount
                    if changed:
                        self._event(db, task, status, student_id)
                db.commit()
        finally:
            if not adopted:
                discard_file(path)

    def _package(self, owner, task_id):
        path = None
        adopted = False
        previous = None
        try:
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(ResumeExportTask, task_id)
                if not self._valid(db, task):
                    db.commit()
                    return
                items = db.scalars(select(ResumeExportItem).where(ResumeExportItem.task_id == task_id)).all()
                rows = [(i.student_id, i.snapshot_json['user']['real_name'], i.status, i.error_message, i.file_path, i.filename) for i in items]
            success = [row for row in rows if row[2] == 'completed']
            if success:
                output = BytesIO()
                manifest = StringIO(newline='')
                writer = csv.writer(manifest)
                writer.writerow(['student_id', 'name', 'status', 'error'])
                for row in rows:
                    writer.writerow([safe_cell(value) for value in row[:4]])
                with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
                    for row in success:
                        try:
                            document = resolve_export_file(row[4])
                            if not row[5] or not S_ISREG(document.stat().st_mode):
                                raise PackageInputError
                            archive.write(document, safe_archive_member(row[5], row[0]))
                        except (FileNotFoundError, ValueError) as exc:
                            raise PackageInputError from exc
                    archive.writestr('manifest.csv', manifest.getvalue().encode('utf-8-sig'))
                archive_bytes = output.getvalue()
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(ResumeExportTask, task_id)
                if self._valid(db, task) and task.status in ('queued', 'processing'):
                    previous = task.archive_path
                    path = atomic_file(archive_bytes, '.zip') if success else None
                    status = ('completed' if len(success) == len(rows) else 'partial') if success else 'failed'
                    error = None
                    if not success:
                        error = (SOURCE_RECREATE if all(row[2] == SOURCE_FAILED for row in rows)
                                 else '所有简历均生成失败，请重试。')
                    changed = db.execute(update(ResumeExportTask).where(
                        ResumeExportTask.id == task_id,
                        ResumeExportTask.status.in_(['queued', 'processing'])
                    ).values(archive_path=path, status=status, error_message=error)).rowcount
                    if changed:
                        self._event(db, task, status)
                    db.commit()
                    adopted = bool(changed)
                else:
                    db.commit()
        except Exception as exc:
            logger.warning('resume_export_package_failed task_id=%s error_type=%s', task_id, type(exc).__name__)
            message = PACKAGE_INPUT_FAILED if isinstance(exc, PackageInputError) else PACKAGE_FAILED
            with self.sessions() as db:
                if not self._fence(db, owner):
                    return
                task = db.get(ResumeExportTask, task_id)
                if self._valid(db, task):
                    db.execute(update(ResumeExportTask).where(ResumeExportTask.id == task_id, ResumeExportTask.status.in_(['queued', 'processing'])).values(status='failed', error_message=message))
                db.commit()
        finally:
            if not adopted:
                discard_file(path)
        if adopted and previous and previous != path:
            with self.sessions() as db:
                if self._fence(db, owner):
                    self._discard_unreferenced(db, previous)
