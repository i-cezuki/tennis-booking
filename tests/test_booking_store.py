from datetime import date
import pytest
from src import booking_store as store

TODAY = date(2026, 12, 8)
OPENING = {'date': '2026-12-12', 'court': 'A面', 'slot': '9:00〜11:00'}


def test_policy_is_off_by_default_and_excludes_three_days(tmp_path):
    assert store.eligible(tmp_path, OPENING, TODAY) == '自動予約は停止中'
    store.configure(tmp_path, enabled=True)
    assert store.eligible(tmp_path, OPENING, TODAY, 2400) is None
    for day in ('2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11'):
        assert '3日以内' in store.eligible(tmp_path, {**OPENING, 'date': day}, TODAY)
    assert '土日祝以外' in store.eligible(tmp_path, {**OPENING, 'date': '2026-12-17'}, TODAY)
    assert '範囲外' in store.eligible(tmp_path, {**OPENING, 'date': '2026-12-26'}, TODAY)
    assert '料金上限' in store.eligible(tmp_path, OPENING, TODAY, 2401)


def test_ng_dates_are_persisted_and_can_be_unblocked(tmp_path):
    store.configure(tmp_path, enabled=True)
    store.set_blocked(tmp_path, '2026-12-12', True)
    assert store.eligible(tmp_path, OPENING, TODAY) == '予定表で予約NG'
    store.set_blocked(tmp_path, '2026-12-12', False)
    assert store.eligible(tmp_path, OPENING, TODAY) is None
    assert store.calendar(tmp_path)['blocked_dates'] == []


@pytest.mark.parametrize('result', ['pending', 'unknown', 'success'])
def test_day_limit_counts_pending_unknown_and_success(tmp_path, result):
    store.configure(tmp_path, enabled=True)
    run_id = store.journal(tmp_path, OPENING, 2400)
    if result != 'pending':
        store.complete(tmp_path, run_id, result)
    assert '1日1枠' in store.eligible(tmp_path, {**OPENING, 'court': 'B面'}, TODAY)
    assert store.eligible(tmp_path, {**OPENING, 'date': '2026-12-13'}, TODAY) is None


def test_calendar_cannot_change_during_submission(tmp_path):
    with store.submission_guard(tmp_path):
        with pytest.raises(ValueError, match='申し込み処理中'):
            store.set_blocked(tmp_path, '2026-12-12', True)
        with pytest.raises(ValueError, match='申し込み処理中'):
            store.configure(tmp_path, enabled=False)


def test_fee_setting_cannot_exceed_authorized_limit(tmp_path):
    with pytest.raises(ValueError):
        store.configure(tmp_path, max_fee_yen=2401)
    with pytest.raises(ValueError):
        store.set_blocked(tmp_path, '2026-02-30', True)


@pytest.mark.parametrize('legacy', [True, False])
def test_shared_calendar_recovery_clears_only_its_error(tmp_path, legacy):
    message = '共有予定表の最新設定を確認できないため、自動予約を見送ります。'
    if legacy:
        store.record_setting(tmp_path, 'last_error', message)
    else:
        assert store.record_error(tmp_path, message, source='shared_calendar')
        assert not store.record_error(tmp_path, message, source='shared_calendar')
    assert store.clear_error(tmp_path, source='shared_calendar')
    assert store.settings(tmp_path)['last_error'] is None
    assert store.settings(tmp_path)['last_error_resolved_at'] > 0
    assert not store.clear_error(tmp_path, source='shared_calendar')


@pytest.mark.parametrize('legacy', [True, False])
def test_calendar_recovery_preserves_unknown_booking_error(tmp_path, legacy):
    message = '申し込み結果を確認できません。'
    if legacy:
        store.record_setting(tmp_path, 'last_error', message)
    else:
        store.record_error(tmp_path, message)
    assert not store.clear_error(tmp_path, source='shared_calendar')
    assert store.settings(tmp_path)['last_error'] == message
