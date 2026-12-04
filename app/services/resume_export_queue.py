"""Task IDs must stay unique even after retained export records are purged."""
from sqlalchemy import func, select

from app.models import ResumeExportLease, ResumeExportTask


def next_resume_export_task_id(db):
    """Allocate inside the same SQLite writer transaction as task admission."""
    lease = db.get(ResumeExportLease, 1)
    if lease is None:
        lease = ResumeExportLease(id=1, last_task_id=0)
        db.add(lease)
    existing = db.scalar(select(func.max(ResumeExportTask.id))) or 0
    lease.last_task_id = max(lease.last_task_id, existing) + 1
    return lease.last_task_id
