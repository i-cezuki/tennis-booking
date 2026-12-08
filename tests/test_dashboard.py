import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from src.dashboard import Handler
from src import run_history


@pytest.fixture
def server(tmp_path):
    class TestHandler(Handler):
        directory = tmp_path
    instance = ThreadingHTTPServer(('127.0.0.1', 0), TestHandler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    yield instance, tmp_path
    instance.shutdown()
    instance.server_close()
    thread.join()


def request(server, path, host='127.0.0.1:8765'):
    connection = http.client.HTTPConnection(*server.server_address, timeout=5)
    connection.request('GET', path, headers={'Host': host})
    response = connection.getresponse()
    result = response.status, response.read(), dict(response.getheaders())
    connection.close()
    return result


def test_dashboard_only_exposes_allowlisted_assets_and_local_hosts(server):
    instance, directory = server
    (directory / 'config.json').write_text('secret')
    status, body, headers = request(instance, '/')
    assert status == 200 and '監視ダッシュボード' in body.decode()
    assert headers['Cache-Control'] == 'no-store'
    assert request(instance, '/.local/config.json')[0] == 404
    assert request(instance, '/api/logs?name=../config.json')[0] == 400
    assert request(instance, '/api/status?hours=999')[0] == 400
    assert request(instance, '/api/status', host='evil.example')[0] == 403


def test_error_details_and_raw_logs_hide_webhook_credentials(server):
    instance, directory = server
    run_id = run_history.start(directory)
    run_history.finish(directory, run_id, 1.5, 'test', 'Error https://discord.com/api/webhooks/123/secret')
    (directory / 'stderr.log').write_text('Error https://discord.com/api/webhooks/123/secret')
    status, body, _ = request(instance, f'/api/runs/{run_id}')
    row = json.loads(body)
    assert status == 200 and row['status'] == 'failed'
    assert 'secret' not in row['error']
    status, body, _ = request(instance, '/api/logs?name=stderr.log')
    assert status == 200 and 'secret' not in json.loads(body)['text']
    assert request(instance, '/api/runs/missing')[0] == 404


def post(instance, path, payload, *, authorized=True):
    import src.dashboard as dashboard
    connection = http.client.HTTPConnection(*instance.server_address, timeout=5)
    headers = {'Host': '127.0.0.1:8765', 'Content-Type': 'application/json'}
    if authorized:
        headers.update({'Origin': 'http://127.0.0.1:8765', 'X-Courtwatch-Token': dashboard.BOOKING_TOKEN})
    connection.request('POST', path, json.dumps(payload), headers)
    response = connection.getresponse()
    result = response.status, json.loads(response.read())
    connection.close()
    return result


def test_ng_calendar_writes_require_same_origin_token(server):
    instance, directory = server
    assert post(instance, '/api/booking/block', {'day': '2026-12-19', 'blocked': True}, authorized=False)[0] == 403
    assert post(instance, '/api/booking/block', {'day': '2026-12-19', 'blocked': True})[0] == 200
    status, data, _ = request(instance, '/api/booking')
    assert status == 200
    assert json.loads(data)['blocked_dates'] == ['2026-12-19']
    assert post(instance, '/api/booking/block', {'day': '2026-02-31', 'blocked': True})[0] == 400
    assert post(instance, '/api/booking/settings', {'enabled': True})[0] == 400
    from src import booking_store
    booking_store.record_setting(directory, 'auth_checked_at', 1)
    booking_store.record_setting(directory, 'flow_checked_at', 1)
    assert post(instance, '/api/booking/settings', {'enabled': True})[0] == 200
    assert booking_store.settings(directory)['enabled'] is True
