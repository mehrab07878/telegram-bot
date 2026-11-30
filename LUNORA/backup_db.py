"""Create a consistent SQLite backup of the LUNORA database."""
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

source = Path(os.getenv("DB_PATH", "lunora.sqlite3"))
if not source.exists():
    raise SystemExit(f"Database not found: {source}")

backup_dir = Path("backups")
backup_dir.mkdir(exist_ok=True)
target = backup_dir / f"lunora-{datetime.now().strftime('%Y%m%d-%H%M%S')}.sqlite3"

with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
    src.backup(dst)

print(f"Backup created: {target.resolve()}")
