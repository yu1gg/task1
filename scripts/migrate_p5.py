"""Stop all app instances before this additive SQLite export queue upgrade."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from sqlalchemy.dialects.sqlite import dialect
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateIndex, CreateTable

from app.config import settings
from app.models import EXPORT_QUEUE_INDEXES, ResumeExportLease


def migrate(path: Path) -> Path | None:
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('数据库不存在，新安装直接启动应用建表即可。')
    with sqlite3.connect(path, timeout=5) as db:
        objects = {row[0] for row in db.execute('SELECT name FROM sqlite_master')}
        needs_column = ('resume_export_tasks' in objects
                        and 'cleanup_after' not in {row[1] for row in db.execute('PRAGMA table_info(resume_export_tasks)')})
        indexes = [index for index in EXPORT_QUEUE_INDEXES if index.table.name in objects and index.name not in objects]
        lease_table = ResumeExportLease.__table__
        if not needs_column and not indexes and lease_table.name in objects:
            return None
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = path.with_name(f'{path.name}.p5-backup-{stamp}')
        with sqlite3.connect(backup) as target:
            db.backup(target)
        db.execute('BEGIN IMMEDIATE')
        try:
            if needs_column:
                db.execute('ALTER TABLE resume_export_tasks ADD COLUMN cleanup_after DATETIME')
            if lease_table.name not in objects:
                db.execute(str(CreateTable(lease_table).compile(dialect=dialect())))
            for index in indexes:
                db.execute(str(CreateIndex(index).compile(dialect=dialect())))
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('数据库完整性检查失败')
            db.commit()
        except Exception:
            db.rollback()
            raise
        return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path)
    args = parser.parse_args()
    url = make_url(settings.database_url)
    if args.database is None and (url.get_backend_name() != 'sqlite' or not url.database or url.database == ':memory:'):
        parser.error('仅支持本地 SQLite 文件')
    backup = migrate(args.database or Path(url.database))
    print(f'P5 migration complete; backup: {backup}' if backup else 'P5 schema already current')


if __name__ == '__main__':
    main()
