"""Private Sites calendar sync. Mac-only service credentials live in Keychain."""
from contextlib import contextmanager, nullcontext
from datetime import date
import json
from pathlib import Path
from urllib.parse import urlsplit

import requests

from src import booking_store
from src.booking_credentials import backend
from src.dates import today_jst, weekend_and_holiday_dates_in_range

SERVICE = 'jp.tennis-booking.shared-calendar'
ACCOUNT = 'site-connection'


class SyncError(RuntimeError):
    pass


def configuration(directory):
    path = Path(directory) / 'shared-calendar.json'
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return data if data.get('enabled') is True else None


def _request(directory, payload=None):
    config = configuration(directory)
    if config is None:
        raise SyncError('共有予定表が未設定です。')
    try:
        saved = backend().get_password(SERVICE, ACCOUNT)
        connection = json.loads(saved) if saved else {}
        url = connection.get('url', '')
        parsed = urlsplit(url)
        if url != config.get('url') or parsed.scheme != 'https' or parsed.query or parsed.fragment or parsed.username:
            raise SyncError('共有予定表の接続先を確認してください。')
        headers = {'OAI-Sites-Authorization': 'Bearer ' + connection['dispatch_token'],
                   'X-Courtwatch-Agent': connection['agent_key']}
        with requests.request('POST' if payload is not None else 'GET', url.rstrip('/') + '/api/agent',
                              headers=headers, json=payload, timeout=10, allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                if response.status_code == 409:
                    raise SyncError('共有予定表で予約NG、または申し込み処理中です。')
                raise SyncError('共有予定表に接続できません。自動予約を見送ります。')
            chunks = []
            size = 0
            for chunk in response.iter_content(8192):
                size += len(chunk)
                if size > 128_000:
                    raise SyncError('共有予定表の応答が大きすぎます。')
                chunks.append(chunk)
            return json.loads(b''.join(chunks))
    except SyncError:
        raise
    except Exception:
        # Never include a requests exception, headers or stored credential.
        raise SyncError('共有予定表の最新設定を確認できないため、自動予約を見送ります。') from None


def sync(directory, *, guarded=False):
    if configuration(directory) is None:
        return
    response = _request(directory)
    blocked = response.get('blocked_dates')
    if not isinstance(blocked, list) or len(blocked) > 1000:
        raise SyncError('共有予定表の形式を確認できません。')
    try:
        if any(not isinstance(day, str) or date.fromisoformat(day).isoformat() != day for day in blocked):
            raise ValueError()
    except (ValueError, TypeError):
        raise SyncError('共有予定表の日付を確認できません。') from None
    with (nullcontext() if guarded else booking_store.submission_guard(directory)):
        with booking_store.connect(directory) as db:
            db.execute('DELETE FROM blocked_dates')
            db.executemany('INSERT OR IGNORE INTO blocked_dates VALUES (?)', [(day,) for day in blocked])


def heartbeat(directory):
    if configuration(directory) is None:
        return
    data = booking_store.calendar(directory)
    reserved = sorted({r['day'] for r in data['reservations']
                       if r['status'] in ('success', 'unknown', 'pending') and r['day'] >= today_jst().isoformat()})
    _request(directory, {'action': 'heartbeat', 'enabled': data['settings']['enabled'],
                         'reserved_days': reserved,
                         'eligible_days': [d.isoformat() for d in weekend_and_holiday_dates_in_range(today_jst(), 120)]})


def set_blocked(directory, day, blocked):
    date.fromisoformat(day)
    if type(blocked) is not bool:
        raise ValueError('予約NGの設定を確認してください。')
    _request(directory, {'action': 'block', 'day': day, 'blocked': blocked})
    sync(directory, guarded=True)


@contextmanager
def lease(directory, day):
    if configuration(directory) is None:
        yield
        return
    response = _request(directory, {'action': 'lease', 'day': day})
    token = response.get('token')
    if not isinstance(token, str) or not token:
        raise SyncError('申し込み直前の共有予定表を確保できませんでした。')
    try:
        yield
    finally:
        try:
            _request(directory, {'action': 'release', 'day': day, 'token': token})
        except SyncError:
            # The lease expires in 90s; never turn a confirmed booking into
            # an apparent failure because releasing the lease was lost.
            pass
