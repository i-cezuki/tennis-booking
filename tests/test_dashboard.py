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
