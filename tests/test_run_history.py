from datetime import datetime
import time
from zoneinfo import ZoneInfo

from src import run_history as history
from src.dashboard import snapshot


def test_success_metrics_and_redaction(tmp_path):
    run_id = history.start(tmp_path)
    history.finish(tmp_path, run_id, 12.5,
                   '[info] fetched 4 dates, 64 slots, 0 open\n[info] 2 new opening(s)\n'
                   'https://discord.com/api/webhooks/123/secret-token')
    with history.connect(tmp_path) as db:
        row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
    assert row['status'] == 'success'
    assert (row['dates'], row['slots'], row['openings']) == (4, 64, 2)
    assert row['duration'] == 12.5
    assert 'secret-token' not in row['logs']


def test_failure_interruption_and_retention(tmp_path):
    first = history.start(tmp_path)
    second = history.start(tmp_path)
    history.finish(tmp_path, second, 1, 'error', 'request failed: https://discord.com/api/webhooks/123/token')
    with history.connect(tmp_path) as db:
        assert db.execute('SELECT status FROM runs WHERE id=?', (first,)).fetchone()[0] == 'interrupted'
        row = db.execute('SELECT * FROM runs WHERE id=?', (second,)).fetchone()
        assert row['status'] == 'failed'
        assert '/123/token' not in row['error']
        db.execute('UPDATE runs SET started_at=? WHERE id=?', (time.time()-31*86400, first))
    history.start(tmp_path)
    with history.connect(tmp_path) as db:
        assert db.execute('SELECT 1 FROM runs WHERE id=?', (first,)).fetchone() is None


def test_legacy_import_is_idempotent_and_keeps_traceback(tmp_path):
    stamp = datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m-%d %H:%M:%S,%f')[:-3]
    (tmp_path / 'watch.log').write_text(
        f'{stamp} INFO [info] fetched 4 dates, 64 slots, 0 open\n'
        f'{stamp} INFO Polling succeeded\n'
        f'{stamp} ERROR Polling failed\nTraceback: secret https://discord.com/api/webhooks/123/token\n'
        'TimeoutError: page timed out\n')
    history.import_legacy(tmp_path)
    history.import_legacy(tmp_path)
    with history.connect(tmp_path) as db:
        rows = list(db.execute('SELECT * FROM runs ORDER BY status'))
    assert len(rows) == 2
    failed = next(r for r in rows if r['status'] == 'failed')
    assert 'TimeoutError' in failed['logs']
    assert '/123/token' not in failed['logs']
    assert all(row['duration'] is None for row in rows)


def test_snapshot_counts_and_stale_health(tmp_path):
    now = datetime(2026, 11, 28, 12, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()
    with history.connect(tmp_path) as db:
        db.execute("INSERT INTO runs (id, started_at, finished_at, status, duration) VALUES ('s', ?, ?, 'success', 10)", (now-180, now-170))
        db.execute("INSERT INTO runs (id, started_at, finished_at, status, duration) VALUES ('f', ?, ?, 'failed', 20)", (now-90, now-70))
    watcher = {'loaded': True, 'interval': 90}
    data = snapshot(tmp_path, now=now, watcher=watcher)
    assert data['health'] == 'error'
    assert data['success_rate'] == 50
    assert data['average_duration'] == 15
    assert sum(b['failed'] for b in data['timeline']) == 1
    data = snapshot(tmp_path, now=now+7200, watcher={'loaded': False, 'interval': 90})
    assert data['health'] == 'stopped'


def test_running_without_completion_becomes_unhealthy(tmp_path):
    now = datetime(2026, 11, 28, 12, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()
    with history.connect(tmp_path) as db:
        db.execute("INSERT INTO runs (id, started_at, status) VALUES ('r', ?, 'running')", (now-200,))
    data = snapshot(tmp_path, now=now, watcher={'loaded': True, 'interval': 90})
    assert data['health'] == 'error'
    assert data['counts']['interrupted'] == 1
