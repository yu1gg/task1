"""Bounded cleanup for private interview records and generated media."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import islice
import logging
from os import scandir
import re
from shutil import disk_usage
from threading import Lock
from time import time

from sqlalchemy import func, or_, select, update

from app.config import settings
from app.db import SessionLocal
from app.models import Interview, InterviewSequence, InterviewTurn
from app.services.audio import AudioError, media_root, resolve_media

logger = logging.getLogger(__name__)
DELETING = "deleting"
BUSY = ("preparing_busy", "report_busy")
BATCH = 16
GENERATED_FILE = re.compile(r"[0-9a-f]{32}\.(?:mp3|wav|m4a|mp4|webm|ogg|aac|flac|bin)(?:\.part)?")
MEDIA_FIELDS = (InterviewTurn.question_audio_path, InterviewTurn.answer_audio_path, InterviewTurn.answer_video_path)


class InterviewBusyError(Exception):
    pass


def cutoff():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return now - timedelta(days=settings.interview_retention_days)


def visible_interview():
    return (Interview.status != DELETING) & (Interview.started_at > cutoff())


def _remember_id(db, minimum):
    record = db.get(InterviewSequence, 1)
    if record is None:
        record = InterviewSequence(id=1, last_id=minimum)
        db.add(record)
    else:
        record.last_id = max(record.last_id, minimum)
    return record


def allocate_interview_id(db):
    """Id allocation and deletion both run inside a SQLite writer transaction."""
    highest = db.scalar(select(func.max(Interview.id))) or 0
    record = _remember_id(db, highest)
    record.last_id += 1
    return record.last_id


def _has_processing_turn(interview_id):
    return select(InterviewTurn.id).where(
        InterviewTurn.interview_id == interview_id, InterviewTurn.status == "processing",
    ).exists()


def _media_reference(name):
    return or_(*(field == name for field in MEDIA_FIELDS))


_media_lock = Lock()
_active_readers = {}


@contextmanager
def media_reader(path):
    with _media_lock:
        available = path.is_file()
        if available:
            _active_readers[path] = _active_readers.get(path, 0) + 1
    try:
        yield available
    finally:
        if available:
            with _media_lock:
                _active_readers[path] -= 1
                if not _active_readers[path]:
                    del _active_readers[path]


def unlink_media(name):
    try:
        resolved = resolve_media(name)
        root = media_root()
        path = root / name
        if path.parent != root or (not path.is_symlink() and resolved.is_dir()):
            return True
        with _media_lock:
            if _active_readers.get(resolved):
                return False
            path.unlink(missing_ok=True)
    except AudioError:
        # Invalid stored paths cannot be addressed from the private media directory.
        return True
    except OSError:
        return False
    return True


class InterviewRetention:
    def __init__(self, sessions=SessionLocal):
        self.sessions = sessions
        self.entries = None
        self.delete_cursor = 0

    def close(self):
        if self.entries is not None:
            self.entries.close()
            self.entries = None

    def _mark(self, db, item):
        item.status = DELETING
        item.context_json = {}
        item.report_json = None
        item.total_score = None
        db.execute(update(InterviewTurn).where(InterviewTurn.interview_id == item.id).values(
            question="", answer_transcript=None, ai_feedback=None, score_json=None, error_message=None,
        ))

    def delete_owned(self, interview_id, student_id):
        with self.sessions() as db:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            item = db.scalar(select(Interview).where(Interview.id == interview_id, Interview.student_id == student_id))
            if item is None:
                raise LookupError
            if item.status != DELETING:
                busy = db.scalar(select(_has_processing_turn(interview_id)))
                if item.status in BUSY or busy:
                    raise InterviewBusyError
                self._mark(db, item)
            db.commit()
        self._purge(interview_id)

    def _purge(self, interview_id):
        with self.sessions() as db:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            item = db.get(Interview, interview_id)
            if item is None or item.status != DELETING:
                return
            names = {name for row in db.execute(select(*MEDIA_FIELDS).where(InterviewTurn.interview_id == item.id))
                     for name in row if name}
            for name in names:
                shared = select(InterviewTurn.id).where(
                    InterviewTurn.interview_id != item.id, _media_reference(name),
                ).exists()
                if not db.scalar(select(shared)) and not unlink_media(name):
                    logger.warning("interview_media_delete_deferred")
                    return
            _remember_id(db, item.id)
            db.delete(item)
            db.commit()

    def _mark_expired(self):
        with self.sessions() as db:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            items = db.scalars(select(Interview).where(
                Interview.started_at <= cutoff(), Interview.status.not_in((*BUSY, DELETING)),
                ~_has_processing_turn(Interview.id),
            ).order_by(Interview.started_at, Interview.id).limit(BATCH)).all()
            for item in items:
                self._mark(db, item)
            db.commit()

    def _retry_deletions(self):
        with self.sessions() as db:
            ids = db.scalars(select(Interview.id).where(
                Interview.status == DELETING, Interview.id > self.delete_cursor,
            ).order_by(Interview.id).limit(BATCH)).all()
        for interview_id in ids:
            self._purge(interview_id)
        self.delete_cursor = ids[-1] if len(ids) == BATCH else 0

    def _clean_orphans(self, root):
        if self.entries is None:
            self.entries = scandir(root)
        stale_before = time() - 24 * 60 * 60
        candidates = list(islice(self.entries, 64))
        if len(candidates) < 64:
            self.close()
        for entry in candidates:
            if not GENERATED_FILE.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                continue
            try:
                if entry.stat(follow_symlinks=False).st_mtime >= stale_before:
                    continue
            except FileNotFoundError:
                continue
            with self.sessions() as db:
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
                reference = select(InterviewTurn.id).where(_media_reference(entry.name)).exists()
                if not db.scalar(select(reference)) and not unlink_media(entry.name):
                    logger.warning("interview_media_delete_deferred")

    def sweep(self):
        self._mark_expired()
        self._retry_deletions()
        try:
            root = media_root()
            if disk_usage(root).free < settings.interview_media_min_free_mib * 1024 * 1024:
                logger.warning("interview_media_low_disk threshold_mib=%s", settings.interview_media_min_free_mib)
            self._clean_orphans(root)
        except OSError:
            self.close()
            logger.warning("interview_media_sweep_failed")
