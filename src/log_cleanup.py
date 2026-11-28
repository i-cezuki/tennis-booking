"""Bound launchd output files without replacing their open file handles."""
import os
from pathlib import Path
import shutil
import time

MAX_BYTES = 2_000_000
BACKUPS = 3
RETENTION_DAYS = 30


def cleanup_logs(directory: Path, now: float | None = None) -> None:
    cutoff = (time.time() if now is None else now) - RETENTION_DAYS * 86400
    for name in ("stdout.log", "stderr.log"):
        path = directory / name
        if path.exists() and path.stat().st_size >= MAX_BYTES:
            for index in range(BACKUPS, 1, -1):
                older = directory / f"{name}.{index - 1}"
                if older.exists():
                    older.replace(directory / f"{name}.{index}")
            # launchd keeps the original inode open. Copy the newest 2 MB
            # then truncate in place so subsequent output still uses path.
            with path.open("r+b") as source:
                source.seek(-MAX_BYTES, os.SEEK_END)
                with (directory / f"{name}.1").open("wb") as archive:
                    shutil.copyfileobj(source, archive)
                source.truncate(0)
    for name, count in (("watch.log", 5), ("stdout.log", BACKUPS), ("stderr.log", BACKUPS)):
        for index in range(1, count + 1):
            archive = directory / f"{name}.{index}"
            if archive.exists() and archive.stat().st_mtime < cutoff:
                archive.unlink()
