"""Reservation policy, blocked dates and durable submission journal."""
from contextlib import contextmanager
from datetime import date, timedelta
import fcntl
import json
from pathlib import Path
import sqlite3
import time
import unicodedata
import uuid

import jpholiday

DEFAULTS = {'enabled': False, 'max_fee_yen': 2400, 'daily_limit': 1,
            'exclude_days': 3, 'people': 2, 'purpose': '硬式テニス'}


@contextmanager
def connect(directory):
    Path(directory).mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(Path(directory) / 'booking.sqlite3', timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS blocked_dates (day TEXT PRIMARY KEY)')
        db.execute('''CREATE TABLE IF NOT EXISTS reservations (
            id TEXT PRIMARY KEY, day TEXT NOT NULL, court TEXT NOT NULL, slot TEXT NOT NULL,
            status TEXT NOT NULL, fee INTEGER, receipt TEXT, error TEXT,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)''')
        yield db
        db.commit()
    finally:
        db.close()


@contextmanager
def submission_guard(directory):
    """Coordinate the final policy check with calendar edits across processes."""
    Path(directory).mkdir(parents=True, exist_ok=True)
    with (Path(directory) / 'booking.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('申し込み処理中です。少し待ってから再度保存してください。') from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def settings(directory):
    with connect(directory) as db:
        result = dict(DEFAULTS)
        result.update({r['key']: json.loads(r['value']) for r in db.execute('SELECT * FROM settings')})
        return result


def configure(directory, *, enabled=None, max_fee_yen=None):
    if max_fee_yen is not None and (type(max_fee_yen) is not int or not 1 <= max_fee_yen <= 2400):
        raise ValueError('料金上限は1〜2,400円です。')
    with submission_guard(directory), connect(directory) as db:
        for key, value in [('enabled', enabled), ('max_fee_yen', max_fee_yen)]:
            if value is not None:
                if key == 'enabled' and type(value) is not bool:
                    raise ValueError('enabled must be boolean')
                db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, json.dumps(value)))


def calendar(directory):
    with connect(directory) as db:
        blocked = [r['day'] for r in db.execute('SELECT day FROM blocked_dates ORDER BY day')]
        rows = [dict(r) for r in db.execute('SELECT * FROM reservations ORDER BY created_at DESC LIMIT 200')]
    return {'settings': settings(directory), 'blocked_dates': blocked, 'reservations': rows}


def set_blocked(directory, day, blocked):
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day or type(blocked) is not bool:
        raise ValueError('日付と予約NGの設定を確認してください。')
    with submission_guard(directory), connect(directory) as db:
        if blocked:
            db.execute('INSERT OR IGNORE INTO blocked_dates VALUES (?)', (day,))
        else:
            db.execute('DELETE FROM blocked_dates WHERE day=?', (day,))


def normalize(text):
    return ''.join(unicodedata.normalize('NFKC', text).split()).replace('~', '〜').replace('～', '〜')


def eligible(directory, opening, today, fee=None):
    config = settings(directory)
    if not config['enabled']:
        return '自動予約は停止中'
    day = date.fromisoformat(opening['date'])
    if day <= today + timedelta(days=3):
        return '利用日が実行日から3日以内'
    if day >= today + timedelta(days=14):
        return '監視対象の14日間の範囲外'
    if day.weekday() < 5 and not jpholiday.is_holiday(day):
        return '土日祝以外'
    if opening['court'] not in ('A面', 'B面', 'C面', 'D面兼ゲートボール場'):
        return '対象外のコート'
    if fee is not None and (type(fee) is not int or fee < 0 or fee > config['max_fee_yen']):
        return '料金上限を超過、または料金を確認できない'
    with connect(directory) as db:
        if db.execute('SELECT 1 FROM blocked_dates WHERE day=?', (day.isoformat(),)).fetchone():
            return '予定表で予約NG'
        # A pending/unknown result may already be reserved remotely. Never
        # retry that date automatically, even after a crash or timeout.
        if db.execute("SELECT COUNT(*) FROM reservations WHERE day=? AND status IN ('pending','unknown','success')",
                      (day.isoformat(),)).fetchone()[0] >= config['daily_limit']:
            return '1日1枠の上限、または申込結果の確認待ち'
    return None


def journal(directory, opening, fee):
    run_id = uuid.uuid4().hex
    now = time.time()
    with connect(directory) as db:
        db.execute('INSERT INTO reservations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                   (run_id, opening['date'], opening['court'], opening['slot'], 'pending', fee, None, None, now, now))
    return run_id


def complete(directory, run_id, status, receipt=None, error=None):
    if status not in ('success', 'unknown', 'failed'):
        raise ValueError('Invalid reservation result')
    from src.run_history import redact
    with connect(directory) as db:
        db.execute('UPDATE reservations SET status=?, receipt=?, error=?, updated_at=? WHERE id=?',
                   (status, receipt, redact(error)[:4000] if error else None, time.time(), run_id))


def record_setting(directory, key, value):
    with connect(directory) as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, json.dumps(value)))


def record_error(directory, message, *, source='booking'):
    from src.run_history import redact
    clean = redact(message)[:2000]
    with connect(directory) as db:
        db.execute('BEGIN IMMEDIATE')
        old = {r['key']: json.loads(r['value']) for r in db.execute('SELECT * FROM settings')}
        now = time.time()
        notify = old.get('last_error') != clean or now - old.get('last_error_notice_at', 0) > 3600
        values = {'last_error': clean, 'last_error_at': now, 'last_error_source': source}
        if notify:
            values['last_error_notice_at'] = now
        db.executemany('INSERT OR REPLACE INTO settings VALUES (?, ?)',
                       [(key, json.dumps(value)) for key, value in values.items()])
    return notify


def clear_error(directory, *, source):
    """Resolve a recovered component without hiding another component's error."""
    with connect(directory) as db:
        db.execute('BEGIN IMMEDIATE')
        old = {r['key']: json.loads(r['value']) for r in db.execute('SELECT * FROM settings')}
        message = old.get('last_error')
        if not message:
            return False
        previous_source = old.get('last_error_source')
        if previous_source is None:
            previous_source = 'shared_calendar' if message.startswith('共有予定表') else 'booking'
        if previous_source != source:
            return False
        values = {'last_error': None, 'last_error_source': None,
                  'last_error_resolved_at': time.time()}
        db.executemany('INSERT OR REPLACE INTO settings VALUES (?, ?)',
                       [(key, json.dumps(value)) for key, value in values.items()])
        return True
