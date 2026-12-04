"""Back up the deployment database and private files while the website is stopped."""

import argparse
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3


def backup(source: Path, destination: Path) -> None:
    source = source.resolve()
    destination = destination.resolve()
    if destination.is_relative_to(source):
        raise ValueError("备份目标必须位于源数据目录之外。")

    database = source / "app.db"
    if not database.is_file() or database.is_symlink():
        raise ValueError("源数据目录必须包含 app.db 数据库文件。")

    destination.mkdir(mode=0o700)
    try:
        with (
            closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as source_db,
            closing(sqlite3.connect(destination / "app.db")) as target_db,
        ):
            source_db.backup(target_db)
            if target_db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("备份库未通过 SQLite 完整性检查。")

        for name in ("interview_audio", "resume_exports"):
            directory = source / name
            if directory.is_symlink():
                raise ValueError(f"备份目录不能是符号链接：{name}")
            if directory.exists():
                shutil.copytree(directory, destination / name, symlinks=True)
        (destination / ".complete").touch()
    except (Exception, KeyboardInterrupt):
        shutil.rmtree(destination)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="data directory containing app.db")
    parser.add_argument("destination", type=Path, help="a new directory outside the source directory")
    args = parser.parse_args()
    try:
        backup(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"备份失败：{error}\n")
    print("数据库和私有文件备份完成。")


if __name__ == "__main__":
    main()
