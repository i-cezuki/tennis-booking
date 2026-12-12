import json
import pytest
from datetime import date
from src import main as main_module


def test_main_sends_notification_when_new_opening(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"2026-08-22": {"A面": {"9:00〜11:00": "×"}}}))

    monkeypatch.setenv("STATE_PATH", str(state_path))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
    monkeypatch.setattr(
        main_module, "weekend_and_holiday_dates_in_range",
        lambda start, num_days: [date(2026, 8, 22)],
    )
    monkeypatch.setattr(
        main_module, "fetch_availability",
        lambda dates: {"2026-08-22": {"A面": {"9:00〜11:00": "○"}}},
    )

    sent = {}
    def fake_send(webhook_url, message):
        sent["webhook_url"] = webhook_url
        sent["message"] = message
    monkeypatch.setattr(main_module, "send_discord_notification", fake_send)

    main_module.main()

    assert sent["webhook_url"] == "https://discord.example/webhook"
    assert "A面" in sent["message"]
    assert json.loads(state_path.read_text()) == {
        "2026-08-22": {"A面": {"9:00〜11:00": "○"}}
    }


def test_main_does_not_notify_when_no_new_opening(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"2026-08-22": {"A面": {"9:00〜11:00": "×"}}}))

    monkeypatch.setenv("STATE_PATH", str(state_path))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
    monkeypatch.setattr(
        main_module, "weekend_and_holiday_dates_in_range",
        lambda start, num_days: [date(2026, 8, 22)],
    )
    monkeypatch.setattr(
        main_module, "fetch_availability",
        lambda dates: {"2026-08-22": {"A面": {"9:00〜11:00": "×"}}},
    )

    called = []
    monkeypatch.setattr(
        main_module, "send_discord_notification",
        lambda webhook_url, message: called.append(True),
    )

    main_module.main()

    assert called == []


def test_main_logs_fetch_summary(tmp_path, monkeypatch, capsys):
    fetched = {
        "2026-08-22": {
            "A面": {"9:00〜11:00": "○", "11:00〜13:00": "×"},
            "B面": {"9:00〜11:00": "×"},
        }
    }
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(fetched))

    monkeypatch.setenv("STATE_PATH", str(state_path))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
    monkeypatch.setattr(
        main_module, "weekend_and_holiday_dates_in_range",
        lambda start, num_days: [date(2026, 8, 22)],
    )
    monkeypatch.setattr(
        main_module, "fetch_availability",
        lambda dates: fetched,
    )
    monkeypatch.setattr(main_module, "send_discord_notification", lambda *a: None)

    main_module.main()

    out = capsys.readouterr().out
    assert "3 slots" in out
    assert "1 open" in out
    assert "0 new opening" in out
    assert "state unchanged" in out


def test_main_logs_state_changed_when_no_new_opening(tmp_path, monkeypatch, capsys):
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"2026-08-22": {"A面": {"9:00〜11:00": "○"}}}))

    monkeypatch.setenv("STATE_PATH", str(state_path))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
    monkeypatch.setattr(
        main_module, "weekend_and_holiday_dates_in_range",
        lambda start, num_days: [date(2026, 8, 22)],
    )
    monkeypatch.setattr(
        main_module, "fetch_availability",
        lambda dates: {"2026-08-22": {"A面": {"9:00〜11:00": "×"}}},
    )
    monkeypatch.setattr(main_module, "send_discord_notification", lambda *a: None)

    main_module.main()

    out = capsys.readouterr().out
    assert "state changed" in out


def test_main_uses_s3_state_backend_when_configured(monkeypatch):
    import boto3
    from moto import mock_aws

    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
        s3 = boto3.client("s3", region_name="ap-northeast-1")
        s3.create_bucket(
            Bucket="test-bucket",
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-1"},
        )
        s3.put_object(
            Bucket="test-bucket",
            Key="state.json",
            Body=json.dumps({"2026-08-22": {"A面": {"9:00〜11:00": "×"}}}).encode(),
        )

        monkeypatch.setenv("STATE_BACKEND", "s3")
        monkeypatch.setenv("STATE_BUCKET", "test-bucket")
        monkeypatch.setenv("STATE_KEY", "state.json")
        monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
        monkeypatch.setattr(
            main_module, "weekend_and_holiday_dates_in_range",
            lambda start, num_days: [date(2026, 8, 22)],
        )
        monkeypatch.setattr(
            main_module, "fetch_availability",
            lambda dates: {"2026-08-22": {"A面": {"9:00〜11:00": "○"}}},
        )
        sent = {}
        monkeypatch.setattr(
            main_module, "send_discord_notification",
            lambda url, msg: sent.update(url=url, msg=msg),
        )

        main_module.main()

        assert "A面" in sent["msg"]
        stored = json.loads(
            s3.get_object(Bucket="test-bucket", Key="state.json")["Body"].read()
        )
        assert stored == {"2026-08-22": {"A面": {"9:00〜11:00": "○"}}}


def test_main_resolves_webhook_url_from_ssm_when_param_set(tmp_path, monkeypatch):
    import boto3
    from moto import mock_aws

    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
        ssm = boto3.client("ssm", region_name="ap-northeast-1")
        ssm.put_parameter(
            Name="/watcher/discord_webhook_url",
            Value="https://discord.example/from-ssm",
            Type="SecureString",
        )

        state_path = tmp_path / "state.json"
        state_path.write_text(json.dumps({"2026-08-22": {"A面": {"9:00〜11:00": "×"}}}))
        monkeypatch.setenv("STATE_PATH", str(state_path))
        monkeypatch.setenv("DISCORD_WEBHOOK_SSM_PARAM", "/watcher/discord_webhook_url")
        monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
        monkeypatch.setattr(
            main_module, "weekend_and_holiday_dates_in_range",
            lambda start, num_days: [date(2026, 8, 22)],
        )
        monkeypatch.setattr(
            main_module, "fetch_availability",
            lambda dates: {"2026-08-22": {"A面": {"9:00〜11:00": "○"}}},
        )
        sent = {}
        monkeypatch.setattr(
            main_module, "send_discord_notification",
            lambda url, msg: sent.update(url=url, msg=msg),
        )

        main_module.main()

        assert sent["url"] == "https://discord.example/from-ssm"


def test_lambda_handler_calls_main_and_returns_status_ok(monkeypatch):
    monkeypatch.setattr(main_module, "_invocation_count", 0)
    called = []
    monkeypatch.setattr(main_module, "main", lambda: called.append(True))

    result = main_module.lambda_handler({}, None)

    assert called == [True]
    assert result == {"statusCode": 200}


def test_should_recycle_false_below_limit():
    assert main_module._should_recycle(count=14, limit=15) is False


def test_should_recycle_true_at_limit():
    assert main_module._should_recycle(count=15, limit=15) is True


def test_lambda_handler_runs_main_then_recycles_at_limit(monkeypatch):
    # Warm Lambda containers reused for hours have been observed to
    # accumulate a Chromium/process-table resource leak that eventually
    # makes every subsequent browser launch fail (see incident history).
    # Rather than rely on AWS's own unpredictable environment-recycling
    # timing (observed taking 1-1.7 hours to kick in once things start
    # failing), the handler proactively kills its own process after a
    # bounded number of invocations so the next invocation is guaranteed a
    # fresh, unleaked environment. It still does this invocation's check
    # first, so the recycling invocation's 5-minute slot is not skipped
    # (with async retries disabled, nothing re-runs it later).
    monkeypatch.setattr(main_module, "_invocation_count", 14)
    monkeypatch.setattr(main_module, "_INVOCATION_LIMIT_BEFORE_RECYCLE", 15)
    calls = []
    monkeypatch.setattr(main_module, "main", lambda: calls.append("main"))
    monkeypatch.setattr(main_module.os, "_exit", lambda code: calls.append(("exit", code)))

    main_module.lambda_handler({}, None)

    assert calls == ["main", ("exit", 1)]


def test_lambda_handler_still_recycles_at_limit_when_main_raises(monkeypatch, capsys):
    monkeypatch.setattr(main_module, "_invocation_count", 14)
    monkeypatch.setattr(main_module, "_INVOCATION_LIMIT_BEFORE_RECYCLE", 15)

    def failing_main():
        raise RuntimeError("scrape failed")

    monkeypatch.setattr(main_module, "main", failing_main)
    exit_calls = []
    monkeypatch.setattr(main_module.os, "_exit", lambda code: exit_calls.append(code))

    main_module.lambda_handler({}, None)

    assert exit_calls == [1]
    # os._exit() discards the in-flight exception, so its traceback must be
    # printed explicitly or the failure would leave no trace in the logs.
    assert "RuntimeError: scrape failed" in capsys.readouterr().err


def test_lambda_handler_runs_main_normally_below_recycle_limit(monkeypatch):
    monkeypatch.setattr(main_module, "_invocation_count", 5)
    monkeypatch.setattr(main_module, "_INVOCATION_LIMIT_BEFORE_RECYCLE", 15)
    main_called = []
    monkeypatch.setattr(main_module, "main", lambda: main_called.append(True))
    exit_calls = []
    monkeypatch.setattr(main_module.os, "_exit", lambda code: exit_calls.append(code))

    result = main_module.lambda_handler({}, None)

    assert exit_calls == []
    assert main_called == [True]
    assert result == {"statusCode": 200}


def test_main_uploads_failure_screenshot_to_s3_when_scrape_raises(tmp_path, monkeypatch):
    import boto3
    from moto import mock_aws

    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
        s3 = boto3.client("s3", region_name="ap-northeast-1")
        s3.create_bucket(
            Bucket="test-bucket",
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-1"},
        )

        monkeypatch.chdir(tmp_path)
        (tmp_path / "failure.png").write_bytes(b"fake-png-bytes")

        monkeypatch.setenv("STATE_BACKEND", "s3")
        monkeypatch.setenv("STATE_BUCKET", "test-bucket")
        monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
        monkeypatch.setattr(
            main_module, "weekend_and_holiday_dates_in_range",
            lambda start, num_days: [date(2026, 8, 22)],
        )

        def raise_scrape_error(dates):
            raise RuntimeError("scrape failed")

        monkeypatch.setattr(main_module, "fetch_availability", raise_scrape_error)

        try:
            main_module.main()
            raised = False
        except RuntimeError:
            raised = True

        assert raised
        uploaded = s3.get_object(Bucket="test-bucket", Key="failures/failure.png")["Body"].read()
        assert uploaded == b"fake-png-bytes"


def test_main_does_not_upload_when_no_failure_screenshot_exists(tmp_path, monkeypatch):
    import boto3
    from moto import mock_aws

    with mock_aws():
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-1")
        s3 = boto3.client("s3", region_name="ap-northeast-1")
        s3.create_bucket(
            Bucket="test-bucket",
            CreateBucketConfiguration={"LocationConstraint": "ap-northeast-1"},
        )

        monkeypatch.chdir(tmp_path)

        monkeypatch.setenv("STATE_BACKEND", "s3")
        monkeypatch.setenv("STATE_BUCKET", "test-bucket")
        monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.example/webhook")
        monkeypatch.setattr(
            main_module, "weekend_and_holiday_dates_in_range",
            lambda start, num_days: [date(2026, 8, 22)],
        )
        monkeypatch.setattr(
            main_module, "fetch_availability",
            lambda dates: (_ for _ in ()).throw(RuntimeError("scrape failed")),
        )

        try:
            main_module.main()
        except RuntimeError:
            pass

        listed = s3.list_objects_v2(Bucket="test-bucket", Prefix="failures/")
        assert listed.get("KeyCount", 0) == 0


def test_log_memory_diagnostics_prints_one_line_and_never_raises(capsys):
    # Runs on hosts without /proc or cgroup files (e.g. macOS) too: every
    # source is best-effort, so it must still print rather than raise.
    main_module._log_memory_diagnostics()

    out = capsys.readouterr().out
    assert out.startswith("[diag] memory ")
    assert out.count("\n") == 1


def test_lambda_handler_logs_memory_diagnostics_even_when_main_raises(monkeypatch):
    monkeypatch.setattr(main_module, "_invocation_count", 0)

    def failing_main():
        raise RuntimeError("scrape failed")

    monkeypatch.setattr(main_module, "main", failing_main)
    diag_calls = []
    monkeypatch.setattr(main_module, "_log_memory_diagnostics", lambda: diag_calls.append(True))

    try:
        main_module.lambda_handler({}, None)
    except RuntimeError:
        pass

    assert diag_calls == [True]


def test_auto_booking_runs_before_discord_and_reports_result(tmp_path, monkeypatch):
    from src import booking_store, auto_booking
    state = tmp_path / 'state.json'
    state.write_text('{}')
    monkeypatch.setenv('STATE_PATH', str(state))
    monkeypatch.setenv('STATE_BACKEND', 'local')
    monkeypatch.setenv('DISCORD_WEBHOOK_URL', 'https://example.test/webhook')
    monkeypatch.delenv('DISCORD_WEBHOOK_SSM_PARAM', raising=False)
    monkeypatch.setenv('BOOKING_LOCAL_DIR', str(tmp_path))
    booking_store.configure(tmp_path, enabled=True)
    monkeypatch.setattr(main_module, 'fetch_availability', lambda dates: {'2026-12-12': {'A面': {'9:00〜11:00': '○'}}})
    events = []
    def book(openings, directory):
        events.append('book')
        return {**openings[0], 'status': 'success', 'fee': 2400, 'receipt': '123456'}
    monkeypatch.setattr(auto_booking, 'book_detected', book)
    def notify(url, content):
        assert '自動予約が完了' in content and '2,400円' in content
        events.append('notify')
    monkeypatch.setattr(main_module, 'send_discord_notification', notify)
    main_module.main()
    assert events == ['book', 'notify']


@pytest.mark.parametrize('heartbeat_fails', [False, True])
def test_calendar_warning_resolves_only_after_full_sync(tmp_path, monkeypatch, heartbeat_fails):
    from src import booking_store, shared_calendar
    state = tmp_path / 'state.json'
    state.write_text('{}')
    monkeypatch.setenv('STATE_PATH', str(state))
    monkeypatch.setenv('STATE_BACKEND', 'local')
    monkeypatch.setenv('BOOKING_LOCAL_DIR', str(tmp_path))
    monkeypatch.setenv('DISCORD_WEBHOOK_URL', 'https://example.test/webhook')
    monkeypatch.delenv('DISCORD_WEBHOOK_SSM_PARAM', raising=False)
    monkeypatch.setattr(main_module, 'fetch_availability', lambda dates: {})
    monkeypatch.setattr(main_module, 'send_discord_notification', lambda *args: None)
    booking_store.record_setting(tmp_path, 'last_error', '共有予定表の最新設定を確認できません。')
    monkeypatch.setattr(shared_calendar, 'sync', lambda directory: None)
    def heartbeat(directory):
        if heartbeat_fails:
            raise shared_calendar.SyncError('共有予定表に接続できません。')
    monkeypatch.setattr(shared_calendar, 'heartbeat', heartbeat)
    main_module.main()
    error = booking_store.settings(tmp_path).get('last_error')
    if heartbeat_fails:
        assert error == '共有予定表に接続できません。'
    else:
        assert error is None
