"""Admission checks for billable requests on the application's SQLite database."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil

from fastapi import HTTPException
from sqlalchemy import Integer, cast, func, select

from app.config import settings
from app.models import ResumeExportTask, UsageEvent

BEIJING = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Limit:
    name: str
    label: str
    rolling: bool = False

    @property
    def maximum(self):
        return getattr(settings, f"quota_{self.name}")


RESUME = Limit("resume_daily", "简历生成")
INTERVIEW = Limit("interview_daily", "新建语音面试")
EXPLANATION = Limit("explanation_daily", "AI 匹配解释")
EXPORT_ITEMS = Limit("export_items_daily", "学生简历导出名额")
JOB_SKILLS = Limit("job_skills_daily", "岗位技能提取")
EXPORT_BURST = Limit("export_burst", "创建或重试导出", rolling=True)
INTERVIEW_RETRY_BURST = Limit("interview_retry_burst", "语音面试重试", rolling=True)
INTERVIEW_RETRY_DAILY = Limit("interview_retry_daily", "语音面试重试")


def begin_admission(db):
    # Lock the SQLite writer before reading counters and mutable queue state.
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def window(limit, now):
    if limit.rolling:
        return now - timedelta(minutes=1), now
    local = now.replace(tzinfo=timezone.utc).astimezone(BEIJING)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = start.astimezone(timezone.utc).replace(tzinfo=None)
    return start, start + timedelta(days=1)


def usage(db, user_id, limit, now):
    start, end = window(limit, now)
    timestamp = UsageEvent.created_at
    in_window = (timestamp > start, timestamp <= end) if limit.rolling else (timestamp >= start, timestamp < end)
    total, first = db.execute(
        select(func.sum(cast(UsageEvent.payload_json["units"].as_integer(), Integer)), func.min(timestamp))
        .where(UsageEvent.user_id == user_id, UsageEvent.event_type == f"quota_{limit.name}", *in_window)
    ).one()
    return max(0, limit.maximum - (total or 0)), first, end


def remaining(db, user_id, limit):
    return usage(db, user_id, limit, utc_now())[0]


def reserve(db, user_id, limit, units=1):
    """Record admission inside the caller's write transaction."""
    now = utc_now()
    available, first, end = usage(db, user_id, limit, now)
    if units > available:
        reset = end
        if limit.rolling:
            reset = first + timedelta(minutes=1) if first else now + timedelta(minutes=1)
        retry_after = max(1, ceil((reset - now).total_seconds()))
        guidance = "请在北京时间次日 00:00 后再试"
        if limit.rolling:
            guidance = f"请在 {retry_after} 秒后再试"
        elif available:
            guidance = f"请减少人数，或{guidance.removeprefix('请')}"
        raise HTTPException(429, f"{limit.label}额度不足，当前剩余 {available}，{guidance}。",
                            headers={"Retry-After": str(retry_after),
                                     "X-RateLimit-Remaining": str(available)})
    if units:
        db.add(UsageEvent(user_id=user_id, event_type=f"quota_{limit.name}",
                          payload_json={"units": units}, created_at=now))


def reserve_provider_call(db, user_id, limit):
    begin_admission(db)
    reserve(db, user_id, limit)
    db.commit()


def reserve_interview_retry(db, user_id):
    reserve(db, user_id, INTERVIEW_RETRY_DAILY)
    reserve(db, user_id, INTERVIEW_RETRY_BURST)


def reserve_export(db, teacher_id, units):
    active = db.scalar(select(func.count()).select_from(ResumeExportTask).where(
        ResumeExportTask.teacher_id == teacher_id,
        ResumeExportTask.status.in_(("queued", "processing")),
        ResumeExportTask.expires_at > utc_now(),
    ))
    if active >= settings.quota_export_active:
        raise HTTPException(429, f"已有 {active} 个导出任务排队或处理中，请等待其中一个任务结束后再试。",
                            headers={"X-RateLimit-Remaining": "0"})
    reserve(db, teacher_id, EXPORT_BURST)
    if units:
        reserve(db, teacher_id, EXPORT_ITEMS, units)
