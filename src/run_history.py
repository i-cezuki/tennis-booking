"""Bounded, local execution telemetry. Never store Discord credentials."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

RETENTION_SECONDS = 30 * 86400
LOG_LIMIT = 32_000
WEBHOOK = re.compile(r"https?://[^\s\"'<>]*?(?:/api(?:/v\d+)?/webhooks/|/webhook)[^\s\"'<>]*", re.I)
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (INFO|ERROR|WARNING) (.*)$")


def redact(text):
    return WEBHOOK.sub("[Webhook URL hidden]", str(text))


@contextmanager
def connect(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "history.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, started_at REAL NOT NULL, finished_at REAL,
            status TEXT NOT NULL, duration REAL, dates INTEGER, slots INTEGER,
            openings INTEGER, error TEXT, logs TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'live')""")
        db.execute("CREATE INDEX IF NOT EXISTS runs_started ON runs(started_at)")
        db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)")
        yield db
        db.commit()
    finally:
        db.close()


def start(directory):
    import uuid
    now = time.time()
    run_id = uuid.uuid4().hex
    with connect(directory) as db:
        # Called only while holding watch.lock: any previous running row
        # belongs to a process that exited without recording completion.
        db.execute("UPDATE runs SET status='interrupted', error='前の実行が完了記録を残さず終了しました' WHERE status='running'")
        db.execute("DELETE FROM runs WHERE started_at < ?", (now - RETENTION_SECONDS,))
        db.execute("INSERT INTO runs (id, started_at, status) VALUES (?, ?, 'running')", (run_id, now))
    return run_id


def finish(directory, run_id, duration, logs, error=None):
    text = redact(logs)
    fetched = re.search(r"fetched (\d+) dates, (\d+) slots", text)
    openings = re.search(r"(\d+) new opening\(s\)", text)
    with connect(directory) as db:
        db.execute("""UPDATE runs SET finished_at=?, status=?, duration=?, dates=?, slots=?,
                   openings=?, error=?, logs=? WHERE id=?""",
                   (time.time(), 'failed' if error else 'success', duration,
                    int(fetched[1]) if fetched else None, int(fetched[2]) if fetched else None,
                    int(openings[1]) if openings else None, redact(error)[:LOG_LIMIT] if error else None,
                    text[-LOG_LIMIT:], run_id))


def import_legacy(directory):
    """Import existing rotating logs once; old runs have unknown duration."""
    with connect(directory) as db:
        if db.execute("SELECT 1 FROM metadata WHERE key='legacy_import'").fetchone():
            return
        earliest_live = db.execute("SELECT MIN(started_at) FROM runs WHERE source='live'").fetchone()[0]
        cutoff = time.time() - RETENTION_SECONDS
        pending = []
        for path in [directory / f"watch.log.{i}" for i in range(5, 0, -1)] + [directory / "watch.log"]:
            if not path.exists():
                continue
            for raw in path.read_text(errors='replace').splitlines():
                match = LINE.match(raw)
                if match and pending and any('Polling failed' in item for item in pending):
                    _import_record(db, pending, earliest_live, cutoff)
                    pending = []
                pending.append(raw)
                if match and match[3] == 'Polling succeeded':
                    _import_record(db, pending, earliest_live, cutoff)
                    pending = []
        if pending and any('Polling failed' in item for item in pending):
            _import_record(db, pending, earliest_live, cutoff)
        db.execute("INSERT INTO metadata VALUES ('legacy_import', 'done')")


def _import_record(db, lines, earliest_live, cutoff):
    parsed = [LINE.match(line) for line in lines]
    parsed = [match for match in parsed if match]
    if not parsed:
        return
    terminal = next((m for m in parsed if m[3] in ('Polling succeeded', 'Polling failed')), None)
    if terminal is None:
        return
    timestamp = datetime.strptime(terminal[1], '%Y-%m-%d %H:%M:%S,%f').replace(tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()
    if timestamp < cutoff or (earliest_live is not None and timestamp >= earliest_live):
        return
    logs = redact('\n'.join(lines))[-LOG_LIMIT:]
    fetched = re.search(r'fetched (\d+) dates, (\d+) slots', logs)
    openings = re.search(r'(\d+) new opening\(s\)', logs)
    failed = terminal[3] == 'Polling failed'
    run_id = 'legacy-' + hashlib.sha256(terminal[0].encode()).hexdigest()[:24]
    db.execute("""INSERT OR IGNORE INTO runs
        (id, started_at, finished_at, status, dates, slots, openings, error, logs, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'legacy')""",
        (run_id, timestamp, timestamp, 'failed' if failed else 'success',
         int(fetched[1]) if fetched else None, int(fetched[2]) if fetched else None,
         int(openings[1]) if openings else None, '過去ログのエラー（詳細を参照）' if failed else None, logs))
