"""Book one detected slot, with policy checks immediately before submission."""
from contextlib import contextmanager
from datetime import date
import re
import time

from src import booking_credentials, booking_store as store, shared_calendar
from src.dates import today_jst
from src.scraper import TOP_PAGE_URL, navigate_to_availability_page


class BookingError(RuntimeError):
    pass


def _advance(page, name):
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.get_by_role('link', name=name).click()


def _menu(page):
    if 'WgR_ModeSelect' not in page.url:
        _menu_multiple(page)


def _menu_multiple(page):
    with page.expect_navigation(wait_until='domcontentloaded'):
        page.get_by_role('link', name=re.compile(r'メニュー$')).first.click()


def dismiss_login_notices(page):
    """Close the site's Remodal notices as well as Bootstrap-style dialogs."""
    from playwright.sync_api import expect

    page.wait_for_load_state('load')
    for close in page.locator('.remodal-close, .modal .close, .modal [data-dismiss="modal"]').all():
        if close.is_visible():
            close.click()
    # Closing animates the overlay. Do not click through it or force a
    # reservation action while it is still covering the menu.
    expect(page.locator('.remodal-overlay:visible, .modal-backdrop:visible')).to_have_count(0)


def login(page):
    credentials = booking_credentials.load()
    stage = '入口'
    try:
        page.goto(TOP_PAGE_URL, wait_until='domcontentloaded')
        with page.expect_navigation(wait_until='domcontentloaded'):
            page.get_by_role('link', name=re.compile('ログイン')).first.click()
        stage = 'スポーツ選択'
        page.get_by_role('radio', name='スポーツ', exact=True).check(force=True)
        stage = '登録番号入力'
        page.locator('#userID').fill(credentials['user_id'])
        stage = 'パスワード入力'
        page.locator('#passWord').fill(credentials['password'])
        stage = 'ログイン送信'
        _advance(page, re.compile('ログイン'))
        stage = 'ログイン完了確認'
        page.get_by_role('link', name=re.compile('ログアウト')).wait_for(timeout=10000)
        stage = 'お知らせを閉じる'
        dismiss_login_notices(page)
    except Exception as error:
        # Playwright call logs can include filled values. Discard the entire
        # original exception, including __context__, at the login boundary.
        raise BookingError(f'予約サイトへのログインに失敗しました（{stage} / {type(error).__name__}）。登録情報または認証画面を確認してください。') from None
    finally:
        credentials.clear()


@contextmanager
def session():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context()
            context.set_default_timeout(12000)
            page = context.new_page()
            login(page)
            yield page
        finally:
            browser.close()


def existing_booking_dates(page):
    """Conservatively block every date appearing in the reservation list."""
    _menu(page)
    _advance(page, re.compile('予約内容の確認・取消'))
    page.get_by_role('heading', name=re.compile('予約.*(?:確認|一覧)')).first.wait_for()
    text = page.locator('body').inner_text()
    # Do not treat a filter form or an unrecognised response as an empty list.
    if not re.search(r'予約|申込', text):
        raise BookingError('既存予約の一覧を確認できませんでした。')
    pages = set()
    result = set()
    for _ in range(20):
        text = page.locator('body').inner_text()
        if text in pages:
            raise BookingError('予約一覧のページ送りを確認できませんでした。')
        pages.add(text)
        for year, month, day in re.findall(r'(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})', text):
            result.add(date(int(year), int(month), int(day)).isoformat())
        next_page = page.get_by_role('link', name=re.compile(r'次(?:のページ|ページ|へ)'))
        if next_page.count() == 0 or not next_page.first.is_visible():
            return result
        with page.expect_navigation(wait_until='domcontentloaded'):
            next_page.first.click()
    raise BookingError('予約一覧の全ページを確認できませんでした。')


def _set_checkbox(page, checkbox, checked):
    if checkbox.is_checked() == checked:
        return
    identifier = checkbox.get_attribute('id')
    label = page.locator(f'label[for="{identifier}"]') if identifier and re.fullmatch(r'[A-Za-z0-9_-]+', identifier) else None
    if label is not None and label.count() == 1:
        label.click()
    else:
        checkbox.set_checked(checked, force=True)
    if checkbox.is_checked() != checked:
        raise BookingError('空き枠の選択状態を確認できません。')


def choose_slot(page, opening):
    _menu(page)
    closed = navigate_to_availability_page(page, [date.fromisoformat(opening['date'])], from_current_menu=True)
    if closed:
        raise BookingError('対象日は予約サイトで休館と表示されています。')
    # Clear any restored selection before choosing exactly one cell.
    for checkbox in page.get_by_role('checkbox').all():
        if checkbox.is_checked():
            _set_checkbox(page, checkbox, False)
    target_table = None
    for table in page.locator('table').all():
        header = table.locator('tr').first.locator('th, td').all()
        if not header:
            continue
        from src.dates import parse_japanese_date
        try:
            table_day = parse_japanese_date(header[0].inner_text()).isoformat()
        except ValueError:
            continue
        if table_day == opening['date']:
            target_table = table
            break
    if target_table is None:
        raise BookingError('対象日の空き状況が見つかりません。')
    headers = target_table.locator('tr').first.locator('th, td').all()
    indexes = [i for i, header in enumerate(headers) if store.normalize(header.inner_text()) == store.normalize(opening['slot'])]
    if len(indexes) != 1:
        raise BookingError('対象の時間帯を一意に確認できません。')
    matching_rows = []
    for row in target_table.locator('tr').all()[1:]:
        cells = row.locator('th, td').all()
        if cells and store.normalize(cells[0].inner_text()) == store.normalize(opening['court']):
            matching_rows.append(cells)
    if len(matching_rows) != 1:
        raise BookingError('対象のコートを一意に確認できません。')
    checkbox = matching_rows[0][indexes[0]].get_by_role('checkbox')
    if checkbox.count() != 1 or not checkbox.is_enabled():
        raise BookingError('対象の空きは既に予約されたか、選択できません。')
    _set_checkbox(page, checkbox, True)
    _advance(page, re.compile('次へ進む'))
    page.get_by_role('heading', name='利用人数', exact=True).wait_for()
    page.locator('input[name="spinnerNinzu"]').fill('2')
    page.get_by_role('radio', name='硬式テニス', exact=True).check(force=True)
    _advance(page, re.compile('確定$'))
    page.get_by_role('heading', name='予約申込 内容確認', exact=True).wait_for()


def confirmation(page, opening):
    """Read structured definition lists, never match the global breadcrumb."""
    fields = {}
    for item in page.locator('dl').all():
        terms = item.locator('dt')
        values = item.locator('dd')
        if terms.count() and values.count():
            fields[store.normalize(terms.first.inner_text())] = values.inner_text()
    def field(label):
        matching = [value for key, value in fields.items() if label in key]
        if len(matching) != 1:
            raise BookingError(f'確認画面の{label}を一意に取得できません。')
        return matching[0]
    when = field('利用日')
    day_match = re.search(r'(\d{4})/(\d{1,2})/(\d{1,2})', when)
    if not day_match or date(*map(int, day_match.groups())).isoformat() != opening['date']:
        raise BookingError('確認画面の利用日が検知した日付と一致しません。')
    if store.normalize(field('時間帯')) != store.normalize(opening['slot']):
        raise BookingError('確認画面の時間帯が検知した枠と一致しません。')
    headings = [store.normalize(x) for x in page.get_by_role('heading', level=4).all_text_contents()]
    target = store.normalize('駒場体育館 駒場庭球場 ' + opening['court'])
    if sum(value == target for value in headings) != 1:
        raise BookingError('確認画面の施設・コートが一致しないか複数の申込があります。')
    if len([x for x in headings if '駒場庭球場' in x]) != 1:
        raise BookingError('1回に申し込めるのは1枠だけです。')
    application = store.normalize(field('申請内容'))
    if '硬式テニス' not in application or not re.search(r'利用人数[「"]?2人', application):
        raise BookingError('使用目的または利用人数が一致しません。')
    fee_match = re.fullmatch(r'\s*([\d,]+)\s*円\s*', field('施設使用料'))
    if not fee_match:
        raise BookingError('施設使用料を確認できません。')
    fee = int(fee_match[1].replace(',', ''))
    equipment = store.normalize(field('備品使用料'))
    if equipment not in ('-', '−', 'ー', '－', '0円'):
        raise BookingError('追加の備品使用料があるため申し込みません。')
    return fee


def submit(page, directory, opening, fee):
    """Persist intent BEFORE clicking. Ambiguous results block all retries."""
    with store.submission_guard(directory):
        shared_calendar.sync(directory, guarded=True)
        with shared_calendar.lease(directory, opening['date']):
            return _submit_locked(page, directory, opening, fee)


def _submit_locked(page, directory, opening, fee):
    reason = store.eligible(directory, opening, today_jst(), fee)
    if reason:
        raise BookingError(reason)
    # Re-read the actual confirmation, including fees, at the last moment.
    if confirmation(page, opening) != fee:
        raise BookingError('申込直前に料金が変わりました。')
    run_id = store.journal(directory, opening, fee)
    try:
        with page.expect_navigation(wait_until='domcontentloaded'):
            page.get_by_role('button', name=re.compile(r'申込$')).click()
        headings = page.get_by_role('heading').all_text_contents()
        complete_heading = any('完了' in h and not any(word in h for word in ('まだ', 'していません', '確認')) for h in headings)
        text = page.locator('body').inner_text()
        receipt = re.search(r'(?:受付|予約|申込)番号\s*[:：]?\s*([A-Za-z0-9-]{4,})', text)
        if not complete_heading or not receipt:
            raise BookingError('申込後の完了画面・予約番号を確認できません。予約一覧を確認してください。')
        store.complete(directory, run_id, 'success', receipt=receipt[1])
        return {'status': 'success', 'fee': fee, 'receipt': receipt[1], **opening}
    except BaseException:
        store.complete(directory, run_id, 'unknown', error='申込を送信した可能性があります。予約一覧で確認するまで、この日の再申込は停止します。')
        raise BookingError('申込結果の確認待ちです。二重予約防止のため、この日の自動予約を停止しました。') from None

def check_login(directory):
    with session() as page:
        existing_booking_dates(page)
    store.record_setting(directory, 'auth_checked_at', time.time())


def book_detected(openings, directory):
    """Try one candidate per poll; the site has a single login session."""
    candidates = [o for o in openings if store.eligible(directory, o, today_jst()) is None]
    if not candidates:
        return None
    candidates.sort(key=lambda o: (o['date'], int(o['slot'].split(':')[0]), o['slot'], o['court']))
    with session() as page:
        reserved = existing_booking_dates(page)
        for opening in candidates:
            if opening['date'] in reserved:
                continue
            choose_slot(page, opening)
            fee = confirmation(page, opening)
            reason = store.eligible(directory, opening, today_jst(), fee)
            if reason:
                print('[booking] skipped: ' + reason)
                return None
            result = submit(page, directory, opening, fee)
            store.clear_error(directory, source='booking')
            return result
    return None
