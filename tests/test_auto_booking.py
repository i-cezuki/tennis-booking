from datetime import date
import pytest
from playwright.sync_api import sync_playwright

from src import auto_booking as booking
from src import booking_store as store

OPENING = {'date': '2026-12-12', 'court': 'C面', 'slot': '15:00〜16:00'}


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def confirmation_html(**overrides):
    values = {'day': '2026/12/12(土)', 'court': 'Ｃ面', 'slot': '15:00～16:00',
              'application': '利用目的「硬式テニス」、利用人数「2人」', 'fee': '1,200 円', 'equipment': '－'}
    values.update(overrides)
    return f'''<h2>予約申込 内容確認</h2><h4>駒場体育館 駒場庭球場 {values['court']}</h4>
    <dl><dt>利用日</dt><dd>{values['day']}</dd></dl>
    <dl><dt>時間帯</dt><dd>{values['slot']}</dd></dl>
    <dl><dt>施設使用料</dt><dd>{values['fee']}</dd></dl>
    <dl><dt>備品使用料</dt><dd>{values['equipment']}</dd></dl>
    <dl><dt>申請内容 申請内容変更</dt><dd>{values['application']}</dd></dl>'''


def test_confirmation_reads_exact_day_court_slot_fee_and_people(page):
    page.set_content(confirmation_html())
    assert booking.confirmation(page, OPENING) == 1200


def test_closed_day_is_rejected_before_selecting_a_slot(page, monkeypatch):
    monkeypatch.setattr(booking, '_menu', lambda page: None)
    monkeypatch.setattr(booking, 'navigate_to_availability_page', lambda *args, **kwargs: {OPENING['date']})
    with pytest.raises(booking.BookingError, match='休館'):
        booking.choose_slot(page, OPENING)


def test_login_notice_closes_remodal_and_waits_for_overlay(page):
    page.set_content('''<div class="remodal-overlay" style="position:fixed;inset:0">
        <div class="remodal"><a class="remodal-close" href="#"
        onclick="setTimeout(()=>this.closest('.remodal-overlay').style.display='none',100);return false">×</a>
        お知らせ</div></div>
        <div class="remodal-overlay" style="display:none"><a class="remodal-close">×</a></div>''')
    booking.dismiss_login_notices(page)
    assert page.locator('.remodal-overlay:visible').count() == 0


@pytest.mark.parametrize('overrides', [
    {'day': '2026/12/13(日)'}, {'court': 'Ａ面'}, {'slot': '13:00～15:00'},
    {'application': '利用目的「ソフトテニス」、利用人数「2人」'},
    {'application': '利用目的「硬式テニス」、利用人数「3人」'},
    {'fee': '未定'}, {'equipment': '1,000円'},
])
def test_mismatched_confirmation_is_never_submitted(page, overrides):
    page.set_content(confirmation_html(**overrides))
    with pytest.raises(booking.BookingError):
        booking.confirmation(page, OPENING)


def test_submit_checks_ng_again_before_final_click(tmp_path, monkeypatch):
    store.configure(tmp_path, enabled=True)
    store.set_blocked(tmp_path, OPENING['date'], True)
    monkeypatch.setattr(booking, 'today_jst', lambda: date(2026,12,8))
    with pytest.raises(booking.BookingError, match='予約NG'):
        booking.submit(None, tmp_path, OPENING, 1200)
    assert store.calendar(tmp_path)['reservations'] == []


def test_ambiguous_submission_is_durable_and_not_retried(tmp_path, monkeypatch):
    store.configure(tmp_path, enabled=True)
    monkeypatch.setattr(booking, 'today_jst', lambda: date(2026,12,8))
    monkeypatch.setattr(booking, 'confirmation', lambda page, opening: 1200)
    class BrokenPage:
        def expect_navigation(self, **kwargs):
            # Intent must already be durable before any final request.
            assert store.calendar(tmp_path)['reservations'][0]['status'] == 'pending'
            raise TimeoutError('Unknown remote result')
    with pytest.raises(booking.BookingError, match='申込結果の確認待ち'):
        booking.submit(BrokenPage(), tmp_path, OPENING, 1200)
    assert store.calendar(tmp_path)['reservations'][0]['status'] == 'unknown'
    assert '1日1枠' in store.eligible(tmp_path, OPENING, date(2026,12,8))


def test_login_failure_does_not_expose_password(monkeypatch):
    monkeypatch.setattr(booking.booking_credentials, 'load', lambda: {'user_id': 'private', 'password': 'secret-token'})
    class BrokenPage:
        def goto(self, *args, **kwargs):
            raise RuntimeError('secret-token')
    with pytest.raises(booking.BookingError) as exc:
        booking.login(BrokenPage())
    assert 'secret-token' not in str(exc.value)
    assert exc.value.__suppress_context__


def test_successful_submission_records_receipt_before_return(tmp_path, monkeypatch):
    store.configure(tmp_path, enabled=True)
    monkeypatch.setattr(booking, 'today_jst', lambda: date(2026,12,8))
    monkeypatch.setattr(booking, 'confirmation', lambda page, opening: 1200)
    from contextlib import nullcontext
    class Result:
        def __init__(self, role):
            self.role = role
        def click(self):
            assert store.calendar(tmp_path)['reservations'][0]['status'] == 'pending'
        def all_text_contents(self):
            return ['予約申込 申込完了']
        def inner_text(self):
            return '予約番号: 123456789'
    class Page:
        def expect_navigation(self, **kwargs):
            return nullcontext()
        def get_by_role(self, role, **kwargs):
            return Result(role)
        def locator(self, selector):
            return Result(selector)
    result = booking.submit(Page(), tmp_path, OPENING, 1200)
    assert result['status'] == 'success' and result['receipt'] == '123456789'
    assert store.calendar(tmp_path)['reservations'][0]['status'] == 'success'
