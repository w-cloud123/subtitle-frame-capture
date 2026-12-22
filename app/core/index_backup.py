from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


def backup_index(path):
    """Copy the committed SQLite snapshot while the caller holds the write reservation."""
    path = Path(path).resolve()
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    with NamedTemporaryFile(prefix="subtitle-index-", suffix=".tmp", dir=folder, delete=False) as file:
        staging = Path(file.name)
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(staging)) as destination:
                source.backup(destination)
                if destination.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("索引备份未通过完整性检查。")
        final = staging.with_suffix(".sqlite3")
        staging.rename(final)
        return final
    finally:
        staging.unlink(missing_ok=True)
