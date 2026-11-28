import fcntl
import json
from datetime import datetime
from src import local_watch
from src import main as main_module


def test_local_run_uses_local_config_and_records_success(tmp_path, monkeypatch):
    monkeypatch.setattr(local_watch, "LOCAL", tmp_path)
    monkeypatch.setattr(local_watch, "datetime", type("Clock", (), {"now": staticmethod(lambda tz: datetime(2026, 11, 28, 12, tzinfo=tz))}))
    (tmp_path / "config.json").write_text(json.dumps({"webhook_url": "https://example.test/webhook"}))
    (tmp_path / "state.json").write_text("{}")
    monkeypatch.setenv("DISCORD_WEBHOOK_SSM_PARAM", "old-aws-setting")
    called = []
    monkeypatch.setattr(main_module, "main", lambda: called.append(True))
    monkeypatch.chdir(tmp_path)
    local_watch.run()
    assert called == [True]
    assert (tmp_path / "last_success").exists()
    import os
    assert "DISCORD_WEBHOOK_SSM_PARAM" not in os.environ
    assert os.environ["STATE_BACKEND"] == "local"


def test_local_run_skips_when_already_locked(tmp_path, monkeypatch):
    monkeypatch.setattr(local_watch, "LOCAL", tmp_path)
    with (tmp_path / "watch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        local_watch.run()  # No config needed: lock prevents execution.
    assert not (tmp_path / "last_success").exists()


def test_failed_run_is_saved_for_dashboard(tmp_path, monkeypatch):
    import pytest
    from src import run_history
    monkeypatch.setattr(local_watch, 'LOCAL', tmp_path)
    monkeypatch.setattr(local_watch, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz: datetime(2026, 11, 28, 12, tzinfo=tz))}))
    (tmp_path / 'config.json').write_text(json.dumps({'webhook_url': 'https://example.test/webhook'}))
    (tmp_path / 'state.json').write_text('{}')
    def failing():
        print('before failure')
        raise RuntimeError('Browser timed out')
    monkeypatch.setattr(main_module, 'main', failing)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        local_watch.run()
    assert error.value.code == 1
    with run_history.connect(tmp_path) as db:
        row = db.execute('SELECT * FROM runs').fetchone()
    assert row['status'] == 'failed'
    assert 'Browser timed out' in row['error']
    assert row['logs'] == 'before failure\n'
    assert not (tmp_path / 'last_success').exists()
