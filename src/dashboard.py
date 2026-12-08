"""Local monitoring dashboard and reservation exclusion calendar."""
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import plistlib
import re
import sqlite3
import secrets
import subprocess
import time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo
import os

from src import run_history, booking_store, shared_calendar
from src.schedule import is_active_hour

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local'
ASSETS = ROOT / 'dashboard'
TZ = ZoneInfo('Asia/Tokyo')
PORT = 8765
BOOKING_TOKEN = secrets.token_urlsafe(32)


def watcher_info():
    label = 'jp.tennis-booking.watcher'
    interval = 90
    try:
        data = plistlib.loads((Path.home() / 'Library/LaunchAgents' / f'{label}.plist').read_bytes())
        interval = int(data['StartInterval'])
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException):
        pass
    try:
        result = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                                capture_output=True, text=True, timeout=3)
        state = re.search(r'^\s*state = (.+)$', result.stdout, re.M)
        exit_code = re.search(r'^\s*last exit code = (.+)$', result.stdout, re.M)
        return {'loaded': result.returncode == 0, 'interval': interval,
                'process_state': state[1] if state else None,
                'last_exit_code': exit_code[1] if exit_code else None}
    except (OSError, subprocess.TimeoutExpired):
        return {'loaded': None, 'interval': interval, 'process_state': None, 'last_exit_code': None}


def snapshot(directory, hours=24, now=None, watcher=None):
    now = time.time() if now is None else now
    since = now - hours * 3600
    with run_history.connect(directory) as db:
        db.execute('DELETE FROM runs WHERE started_at < ?', (now - run_history.RETENTION_SECONDS,))
        rows = [dict(row) for row in db.execute('''SELECT id, started_at, finished_at, status,
            duration, dates, slots, openings, error, source FROM runs
            WHERE started_at >= ? ORDER BY started_at DESC LIMIT 20000''', (since,))]
        latest = db.execute('SELECT started_at, finished_at, status FROM runs ORDER BY started_at DESC LIMIT 1').fetchone()
        completed_latest = db.execute("SELECT status FROM runs WHERE status != 'running' ORDER BY started_at DESC LIMIT 1").fetchone()
        success = db.execute("SELECT MAX(finished_at) FROM runs WHERE status='success'").fetchone()[0]
    # A hard-killed worker cannot run finally. Surface it even before the
    # next invocation acquires watch.lock and marks it interrupted.
    for row in rows:
        if row['status'] == 'running' and now - row['started_at'] > 180:
            row['status'] = 'interrupted'
            row['error'] = '完了記録がありません（150秒の実行上限を超過）'
    watcher = watcher_info() if watcher is None else watcher
    active_hours = is_active_hour(datetime.fromtimestamp(now, TZ).hour)
    running = bool(latest and latest['status'] == 'running' and now - latest['started_at'] <= 180)
    if watcher['loaded'] is False:
        health, reason = 'stopped', '監視サービスが停止しています'
    elif not active_hours:
        health, reason = 'scheduled', '監視時間外です。次回は04:00以降に確認します'
    elif completed_latest and completed_latest['status'] in ('failed', 'interrupted'):
        health, reason = 'error', '直近の実行でエラーが発生しました'
    elif latest and latest['status'] == 'running' and not running:
        health, reason = 'error', '実行の完了記録がありません'
    elif success is None or now - success > max(300, watcher['interval'] * 3):
        health, reason = 'warning', 'まだ成功記録がないか、最終成功から時間が経っています'
    else:
        health, reason = 'healthy', '直近の取得は正常に完了しています'
    counts = {name: sum(row['status'] == name for row in rows)
              for name in ('success', 'failed', 'interrupted', 'running')}
    completed = counts['success'] + counts['failed'] + counts['interrupted']
    durations = sorted(row['duration'] for row in rows if row['duration'] is not None)
    bucket_seconds = max(60, int(hours * 3600 / 60))
    timeline = []
    for i in range(60):
        lower = since + i * bucket_seconds
        selected = [r for r in rows if lower <= r['started_at'] < lower + bucket_seconds]
        timeline.append({'time': lower, 'success': sum(r['status'] == 'success' for r in selected),
                         'failed': sum(r['status'] in ('failed', 'interrupted') for r in selected),
                         'running': sum(r['status'] == 'running' for r in selected)})
    sizes = []
    for name in ('watch.log', 'stdout.log', 'stderr.log'):
        files = [directory / name] + [directory / f'{name}.{i}' for i in range(1, 6)]
        sizes.append({'name': name, 'bytes': sum(p.stat().st_size for p in files if p.exists())})
    return {'now': now, 'hours': hours, 'health': health, 'reason': reason,
            'active_hours': active_hours, 'running': running, 'last_success': success,
            'watcher': watcher, 'counts': counts, 'total': len(rows),
            'success_rate': round(counts['success'] / completed * 100, 1) if completed else None,
            'average_duration': round(sum(durations) / len(durations), 2) if durations else None,
            'p95_duration': round(durations[math.ceil(len(durations) * .95) - 1], 2) if durations else None,
            'openings': sum(r['openings'] or 0 for r in rows if r['status'] == 'success'),
            'runs': rows, 'timeline': timeline, 'log_sizes': sizes}


class Handler(BaseHTTPRequestHandler):
    directory = LOCAL

    def log_message(self, format, *args):
        # Request logging would grow forever in launchd's stderr.
        pass

    def send(self, status, body, mime='application/json; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, status=200):
        self.send(status, json.dumps(data, ensure_ascii=False).encode())

    def do_POST(self):
        allowed = (f'127.0.0.1:{PORT}', f'localhost:{PORT}')
        if (self.headers.get('Host') not in allowed
                or self.headers.get('Origin') not in tuple('http://' + host for host in allowed)
                or self.headers.get('X-Courtwatch-Token') != BOOKING_TOKEN):
            return self.json({'error': '保存元の画面を確認してください。再読み込みして再試行してください。'}, 403)
        if self.headers.get('Content-Type') != 'application/json':
            return self.json({'error': 'JSON required'}, 415)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                return self.json({'error': 'Invalid body size'}, 400)
            data = json.loads(self.rfile.read(length))
            path = urlsplit(self.path).path
            if path == '/api/booking/block':
                if shared_calendar.configuration(self.directory):
                    shared_calendar.set_blocked(self.directory, data['day'], data['blocked'])
                else:
                    booking_store.set_blocked(self.directory, data['day'], data['blocked'])
            elif path == '/api/booking/settings':
                if set(data) != {'enabled'} or type(data['enabled']) is not bool:
                    raise ValueError('有効・停止の指定を確認してください。')
                if data['enabled'] and not all(booking_store.settings(self.directory).get(k) for k in ('auth_checked_at', 'flow_checked_at')):
                    raise ValueError('先にログインと申込前の画面遷移テストを完了してください。')
                booking_store.configure(self.directory, enabled=data['enabled'])
            else:
                return self.json({'error': 'Not found'}, 404)
            return self.json({'ok': True})
        except (ValueError, KeyError, TypeError, shared_calendar.SyncError) as error:
            return self.json({'error': str(error)}, 400)
        except (OSError, sqlite3.Error):
            return self.json({'error': '保存できませんでした。再試行してください。'}, 503)

    def do_GET(self):
        # Reject DNS rebinding and do not offer CORS access from other sites.
        if self.headers.get('Host') not in (f'127.0.0.1:{PORT}', f'localhost:{PORT}'):
            return self.json({'error': 'Local access only'}, 403)
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            if url.path == '/api/booking':
                data = booking_store.calendar(self.directory)
                shared = shared_calendar.configuration(self.directory)
                data['shared_site_url'] = shared['url'] if shared else None
                data['csrf_token'] = BOOKING_TOKEN
                from src.dates import weekend_and_holiday_dates_in_range
                today = datetime.now(TZ).date()
                data['today'] = today.isoformat()
                data['first_allowed_day'] = (today + timedelta(days=4)).isoformat()
                data['eligible_dates'] = [d.isoformat() for d in weekend_and_holiday_dates_in_range(today, 120)]
                return self.json(data)
            if url.path == '/api/status':
                hours = int(query.get('hours', ['24'])[0])
                if hours not in (1, 6, 24, 168):
                    return self.json({'error': 'Invalid time range'}, 400)
                return self.json(snapshot(self.directory, hours))
            if url.path.startswith('/api/runs/'):
                run_id = url.path.removeprefix('/api/runs/')
                with run_history.connect(self.directory) as db:
                    row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
                return self.json(dict(row)) if row else self.json({'error': 'Run not found'}, 404)
            if url.path == '/api/logs':
                name = query.get('name', ['watch.log'])[0]
                if name not in ('watch.log', 'stdout.log', 'stderr.log'):
                    return self.json({'error': 'Unknown log'}, 400)
                path = self.directory / name
                content = ''
                if path.exists():
                    with path.open('rb') as file:
                        file.seek(max(0, path.stat().st_size - 48_000))
                        content = file.read(48_000).decode(errors='replace')
                return self.json({'name': name, 'text': run_history.redact(content)})
            assets = {'/': ('index.html', 'text/html; charset=utf-8'),
                      '/dashboard.css': ('dashboard.css', 'text/css; charset=utf-8'),
                      '/dashboard.js': ('dashboard.js', 'text/javascript; charset=utf-8')}
            if url.path in assets:
                name, mime = assets[url.path]
                return self.send(200, (ASSETS / name).read_bytes(), mime)
            self.json({'error': 'Not found'}, 404)
        except (ValueError, OSError, sqlite3.Error):
            self.json({'error': 'データを読み込めませんでした。次の更新をお待ちください。'}, 503)


def main():
    run_history.import_legacy(LOCAL)
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print(f'Dashboard: http://127.0.0.1:{PORT}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
