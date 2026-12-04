"""Snapshot and bounded filesystem operations for durable teacher exports."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select

from app.config import settings
from app.models import ResumeExportItem, StudentProfile
from app.schemas import ResumeContent
from app.services.resume import ResumeSourceError, prepare_resume_source

SOURCE_FAILED = 'source_failed'
SOURCE_RECREATE = '请修正资料后重新创建导出任务。'
PACKAGE_FAILED = '压缩包生成失败，请重试。'
PACKAGE_INPUT_FAILED = '已生成的简历文件缺失或无法使用，请重新创建导出任务。'


def snapshot_student(user, profile):
    allowed = bool(profile and profile.share_contacts)
    return dict(user=dict(id=user.id, real_name=user.real_name), profile=None if profile is None else {
        key: deepcopy(getattr(profile, key, None))
        for key in ('summary', 'education_json', 'skills_json', 'projects_json', 'internships_json', 'awards_json')
    }, contact=dict(allowed=allowed, revision=getattr(profile, 'contact_revision', 0) or 0,
                    phone=(profile.phone or '') if allowed else '', email=(profile.email or '') if allowed else ''))


def snapshot_resume_inputs(snapshot, job_snapshot):
    user = snapshot.get('user')
    profile = snapshot.get('profile')
    if ((profile is not None and not isinstance(profile, dict)) or not isinstance(user, dict)
            or 'real_name' not in user or 'title' not in job_snapshot):
        raise ResumeSourceError('简历快照格式无效。')
    job = dict(job_snapshot)
    job['skills'] = [
        SimpleNamespace(name=skill.get('name', '') if isinstance(skill, dict) else skill)
        for skill in job.get('skills', [])
    ]
    profile_data = None if profile is None else SimpleNamespace(**{'summary': None, **profile})
    return SimpleNamespace(**user), profile_data, SimpleNamespace(**job)


def validate_snapshot_source(snapshot, job_snapshot):
    prepare_resume_source(*snapshot_resume_inputs(snapshot, job_snapshot))
    snapshot_resume_contact(snapshot)


def snapshot_resume_contact(snapshot):
    contact = snapshot.get('contact', {})
    values = {field: contact.get(field, '') if contact.get('allowed') else '' for field in ('phone', 'email')}
    try:
        ResumeContent(name='学生', **values)
    except ValidationError:
        raise ResumeSourceError('联系方式不符合简历格式，请修改资料后重试。') from None
    return values


def snapshot_error_message(error):
    message = str(error)
    if message.endswith('后重试。'):
        return message.removesuffix('重试。') + '重新创建导出任务。'
    if message.endswith('再生成简历。'):
        return message.removesuffix('再生成简历。') + '后重新创建导出任务。'
    return message + SOURCE_RECREATE


def export_failures(task, items):
    """Return retryable item IDs and messages for permanent source failures."""
    retryable = []
    permanent = {}
    for item in items:
        if item.status == SOURCE_FAILED:
            permanent[item.id] = item.error_message
        elif item.status == 'failed' and task.status in ('partial', 'failed'):
            # Exports created before source validation used one generic failure status.
            try:
                validate_snapshot_source(item.snapshot_json, task.job_snapshot)
            except ResumeSourceError as exc:
                permanent[item.id] = snapshot_error_message(exc)
            else:
                retryable.append(item.id)
    return retryable, permanent


def can_retry_export(task, retryable):
    return (task.status in ('partial', 'failed') and task.error_message != PACKAGE_INPUT_FAILED
            and (bool(retryable) or task.error_message == PACKAGE_FAILED))


def export_root():
    return (settings.data_dir / 'resume_exports').resolve()


def resolve_export_file(relative):
    if not relative or Path(relative).is_absolute() or PureWindowsPath(relative).is_absolute() or PureWindowsPath(relative).drive:
        raise ValueError('Invalid export path')
    path = (export_root() / relative).resolve()
    if not path.is_relative_to(export_root()) or path == export_root() or '..' in PureWindowsPath(relative).parts:
        raise ValueError('Invalid export path')
    return path


def contacts_current(db, task):
    for item in db.scalars(select(ResumeExportItem).where(ResumeExportItem.task_id == task.id)):
        contact = item.snapshot_json.get('contact', {})
        if contact.get('allowed'):
            profile = db.get(StudentProfile, item.student_id, populate_existing=True)
            if (profile is None or not profile.share_contacts or profile.contact_revision != contact['revision']
                    or (profile.phone or '') != contact['phone'] or (profile.email or '') != contact['email']):
                return False
    return True


def discard_file(relative):
    """Retain a persisted reference when deletion fails, so cleanup can retry."""
    if not relative:
        return True
    try:
        resolve_export_file(relative).unlink(missing_ok=True)
        return True
    except (OSError, ValueError):
        return False


def cleanup_task_files(db, task):
    if discard_file(task.archive_path):
        task.archive_path = None
    scrub = task.status in ('expired', 'invalidated') or task.expires_at <= datetime.utcnow()
    for item in db.scalars(select(ResumeExportItem).where(ResumeExportItem.task_id == task.id)):
        if discard_file(item.file_path):
            item.file_path = None
        if scrub:
            item.snapshot_json = {'user': {'id': item.student_id}}
            item.filename = None
    if scrub:
        task.job_snapshot = {}
