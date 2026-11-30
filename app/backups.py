"""Nightly copies of every database (accounts and each person's workspace), for a copy of the app on a server.

Turn on with JOB_AGENT_BACKUPS=on (fly.toml does). Once a day, data/backups/<date>/ gets a consistent copy of
data/accounts.db and data/users/<id>/job_agent.db, made with SQLite's backup API (safe while the app is writing).
The last KEEP_DAYS days are kept. Fly.io also snapshots the whole disk daily; scripts/fly_backup.sh downloads a
copy to your Mac.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from datetime import date
from pathlib import Path

from app.observability import logger

KEEP_DAYS = 14
CHECK_SECONDS = 3600


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    b = sqlite3.connect(dst)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def backup_now(root: Path, today: date | None = None) -> Path | None:
    """Copy today's databases (once per day) and remove copies older than KEEP_DAYS. Returns the new folder."""
    root = Path(root)
    target = root / "backups" / (today or date.today()).isoformat()
    made = None
    if not target.exists():
        tmp = target.with_name(target.name + ".partial")
        shutil.rmtree(tmp, ignore_errors=True)
        sources = [root / "accounts.db", *sorted((root / "users").glob("*/job_agent.db"))]
        for src in sources:
            if src.exists():
                _copy(src, tmp / src.relative_to(root))
        tmp.mkdir(parents=True, exist_ok=True)
        tmp.rename(target)                         # a folder with a date is always complete
        made = target
        logger.info("backup made: %s databases", len(sources))
    days = sorted(p for p in (root / "backups").iterdir() if p.is_dir() and not p.name.endswith(".partial"))
    for old in days[:-KEEP_DAYS]:
        shutil.rmtree(old, ignore_errors=True)
    return made


def start(root: Path) -> threading.Thread:
    stop = threading.Event()

    def run():
        while not stop.is_set():
            try:
                backup_now(root)
            except Exception:                      # a failed backup never stops the app; it is tried again
                logger.exception("backup failed")
            stop.wait(CHECK_SECONDS)

    thread = threading.Thread(target=run, name="backups", daemon=True)
    thread.start()
    return thread
