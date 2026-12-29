"""Regression coverage for year-end closures without weakening completeness."""
from datetime import date, timedelta

import pytest
from playwright.sync_api import sync_playwright

from src import scraper


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def grid_html(*, missing='休館', wrong_value=False):
    start = date(2026, 12, 29)
    headers, cells = [], []
    for offset in range(14):
        day = start + timedelta(days=offset)
        headers.append(f'<th>{day.day}<br>日</th>')
        if day <= date(2027, 1, 4):
            cells.append(f'<td><label>{missing}</label></td>')
        else:
            value = '20260109' if wrong_value else day.strftime('%Y%m%d')
            # Restored selection must be cleared even outside requested days.
            cells.append(f'<td><input type="checkbox" checked value="{value}00103   0"><label>×</label></td>')
    return f'''<input id="dpStartDate" value="2026/12/29">
        <table><tr><th>2026年12月</th><th>定員</th>{''.join(headers)}</tr>
        <tr><td>駒場庭球場</td><td>－</td>{''.join(cells)}</tr></table>'''


def test_closed_days_and_new_year_selection_are_distinguished(page):
    page.set_content(grid_html())
    targets = [date(2027, 1, d) for d in (1, 2, 3, 9, 10, 11)]
    assert scraper.select_target_dates(page, targets) == {'2027-01-01', '2027-01-02', '2027-01-03'}
    selected = page.locator('input[type=checkbox]:checked').evaluate_all('(els)=>els.map(e=>e.value.slice(0,8))')
    assert selected == ['20270109', '20270110', '20270111']


@pytest.mark.parametrize('text', ['×', '－', '', 'メンテナンス'])
def test_missing_checkbox_is_not_assumed_closed(page, text):
    page.set_content(grid_html(missing=text))
    with pytest.raises(RuntimeError, match='休館表示を確認できません'):
        scraper.select_target_dates(page, [date(2027, 1, 1)])


def test_checkbox_value_must_match_full_date(page):
    page.set_content(grid_html(wrong_value=True))
    with pytest.raises(RuntimeError, match='日付が一致しません'):
        scraper.select_target_dates(page, [date(2027, 1, 9)])


def test_target_outside_grid_is_rejected(page):
    page.set_content(grid_html())
    with pytest.raises(RuntimeError, match='範囲内にありません'):
        scraper.select_target_dates(page, [date(2027, 2, 9)])


@pytest.mark.parametrize('all_closed', [False, True])
def test_fetch_counts_confirmed_closed_days_without_detail_tables(monkeypatch, all_closed):
    closed = {'2027-01-01'}
    targets = [date(2027, 1, 1)]
    if not all_closed:
        targets.append(date(2027, 1, 9))
    monkeypatch.setattr(scraper, 'navigate_to_availability_page', lambda page, dates: closed)
    calls = []
    def extract(page):
        calls.append(True)
        return {'2027-01-09': {'A面': {'9:00〜11:00': '×'}}}
    monkeypatch.setattr(scraper, 'extract_date_tables', extract)
    result = scraper.fetch_availability(targets)
    assert result['2027-01-01'] == {}
    assert bool(calls) is not all_closed
    assert set(result) == {d.isoformat() for d in targets}


def test_confirmed_closure_does_not_hide_missing_operating_day(monkeypatch):
    monkeypatch.setattr(scraper, 'navigate_to_availability_page', lambda page, dates: {'2027-01-01'})
    monkeypatch.setattr(scraper, 'extract_date_tables', lambda page: {})
    monkeypatch.setattr(scraper, 'log_raw_tcp_connectivity', lambda *args: None)
    # Avoid leaving the expected failure screenshot in the repository root.
    from playwright.sync_api import Page
    monkeypatch.setattr(Page, 'screenshot', lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match='missing dates.*2027-01-09'):
        scraper.fetch_availability([date(2027, 1, 1), date(2027, 1, 9)])
