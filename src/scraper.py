import os
import shutil
import socket
import sys
import tempfile
import unicodedata
from datetime import date, datetime, timedelta

from src.dates import parse_japanese_date

COURTS = ["A面", "B面", "C面", "D面兼ゲートボール場"]
SLOTS = ["9:00〜11:00", "11:00〜13:00", "13:00〜15:00", "15:00〜17:00", "17:00〜18:00"]

TOP_PAGE_URL = "https://resv.city.meguro.tokyo.jp/Web/"
FACILITY_NAME = "駒場体育館"
COURT_ROW_NAME = "駒場庭球場"


def extract_date_tables(page) -> dict:
    """Parse every date-block table currently on `page` into
    {iso_date: {court: {slot: symbol}}}.
    """
    result = {}
    # Structural table traversal uses raw tag locators (table/tr/th/td), not
    # ARIA roles (table/row/columnheader/cell): role="columnheader" inference
    # for a <th> with no explicit scope depends on table-structure heuristics
    # that proved unreliable in GitHub Actions' headless environment (it
    # either lagged behind DOM attachment or never resolved), even though the
    # exact same page rendered correctly (confirmed via screenshot). Tag
    # locators query the DOM directly and don't depend on that computation.
    tables = page.locator("table").all()

    for table in tables:
        rows = table.locator("tr").all()
        header_cells = rows[0].locator("th, td").all() if rows else []
        if not header_cells:
            continue

        date_text = header_cells[0].inner_text().strip()
        iso_date = parse_japanese_date(date_text).isoformat()
        # Each slot header's text is split across child <span> elements
        # (e.g. "9:00<span>～</span>11:00"), so a plain .strip() leaves
        # embedded whitespace/newlines between the pieces. Collapse all
        # whitespace with no separator to rejoin them, then convert the
        # live site's fullwidth tilde (U+FF5E "～") to the canonical wave
        # dash (U+301C "〜") that SLOTS uses -- these look alike but are
        # different code points, and NFKC does not map one to the other.
        raw_labels = [cell.inner_text() for cell in header_cells[2:]]
        slot_labels = ["".join(label.split()).replace("～", "〜") for label in raw_labels]

        day_data = {}
        for row in rows[1:]:  # skip header row
            cells = row.locator("th, td").all()
            if not cells:
                continue
            # The live site renders court names with full-width Latin
            # letters (e.g. "Ａ面"); NFKC-normalize to the half-width form
            # COURTS uses (e.g. "A面") so both the live site and the
            # ASCII fixtures used in tests match the same way.
            court_name = unicodedata.normalize("NFKC", cells[0].inner_text().strip())
            if court_name not in COURTS:
                continue

            # Slot cells render their symbol as visible cell text in both
            # states the live site uses: read-only cells are plain
            # <td><label>×</label></td> with no <input>, and interactive
            # cells are <td><input type="checkbox">...<label>○</label></td>.
            # Neither carries the symbol in an aria-label attribute, so read
            # each slot cell's own text directly instead of going through
            # checkbox roles/attributes.
            slot_cells = cells[2:]
            slot_values = {}
            for slot_label, slot_cell in zip(slot_labels, slot_cells):
                slot_values[slot_label] = slot_cell.inner_text().strip()
            day_data[court_name] = slot_values

        result[iso_date] = day_data

    return result


def select_target_dates(page, target_dates: list[date]) -> set[str]:
    """Select requested operating days; return only explicitly closed dates.

    A closed facility has no checkbox and no time-slot table on the next
    page. Never infer closure merely from a missing checkbox or table.
    """
    from playwright.sync_api import expect

    table = page.locator('table').first
    headers = table.locator('tr').first.locator('th, td')
    # 表示 refreshes the grid asynchronously. Wait for the two-week grid,
    # rather than reading the previous one-week response during the refresh.
    expect(headers).to_have_count(16)
    start = datetime.strptime(page.locator('#dpStartDate').input_value(), '%Y/%m/%d').date()
    row = page.get_by_role('row').filter(has=page.get_by_role('cell', name=COURT_ROW_NAME, exact=True))
    expect(row).to_have_count(1)
    cells = row.get_by_role('cell')
    expect(cells).to_have_count(16)
    columns = {}
    for index in range(2, 16):
        day = start + timedelta(days=index - 2)
        text = headers.nth(index).inner_text().strip().split()
        if not text or text[0] != str(day.day):
            raise RuntimeError('施設別空き状況の日付見出しを確認できません。')
        columns[day] = cells.nth(index)
    if not set(target_dates) <= columns.keys():
        raise RuntimeError('監視対象の日付が施設別空き状況の範囲内にありません。')

    # A logged-in browser may restore a prior selection. Select exactly the
    # requested dates, including when called by the automatic booking flow.
    for checkbox in row.get_by_role('checkbox').all():
        if checkbox.is_checked():
            checkbox.set_checked(False, force=True)
    closed = set()
    for day in target_dates:
        cell = columns[day]
        checkbox = cell.get_by_role('checkbox')
        if checkbox.count() == 0 and cell.inner_text().strip() == '休館':
            closed.add(day.isoformat())
            continue
        if checkbox.count() != 1 or not checkbox.is_enabled():
            raise RuntimeError(f'{day.isoformat()} の選択欄または休館表示を確認できません。')
        value = checkbox.get_attribute('value') or ''
        if not value.startswith(day.strftime('%Y%m%d')):
            raise RuntimeError('施設別空き状況の選択欄と日付が一致しません。')
        checkbox.check(force=True)
        if not checkbox.is_checked():
            raise RuntimeError('施設別空き状況の日付を選択できません。')
    return closed


def navigate_to_availability_page(page, target_dates: list[date], *, from_current_menu=False) -> set[str]:
    """Drive `page` from the top page to the 時間帯別空き状況 page with
    `target_dates` selected for 駒場庭球場. After this call, page.content()
    contains the date-block tables that extract_date_tables() expects.
    Returns dates explicitly marked 休館, which have no time-slot tables.
    If all requested dates are closed, stay on the facility grid.
    """
    if not from_current_menu:
        page.goto(TOP_PAGE_URL)
    page.get_by_role("button", name="スポーツ施設").click()
    page.get_by_role("cell", name=FACILITY_NAME).click()
    page.get_by_role("link", name="次へ進む").click()

    # 施設別空き状況: show a 2-week window starting today so all target
    # dates are visible in one grid. Clicking 表示 triggers an in-place
    # AJAX refresh (no URL change) that briefly detaches the table.
    #
    # Header cells are read via raw tag locators (`th, td` on the first
    # <tr>), not role="columnheader": Chromium infers columnheader/rowheader
    # for a <th> without an explicit scope attribute from table-structure
    # heuristics, and that inference proved unreliable in the GitHub Actions
    # headless environment -- it either lagged well behind DOM attachment or
    # never resolved at all, while role="cell" (unambiguous for <td>, used
    # below for the data rows) was consistently reliable. Tag-based locators
    # query the DOM directly and sidestep that accessibility-tree computation
    # entirely.
    page.get_by_role("radio", name="2週間").check()
    page.get_by_role("button", name="表示").click()

    closed = select_target_dates(page, target_dates)
    if len(closed) == len(target_dates):
        return closed

    # This click is a full page navigation (施設別空き状況 -> 時間帯別空き状況),
    # unlike the 表示 click above. Wrap it so we wait for that navigation
    # to complete rather than racing extract_date_tables() against the
    # still-live previous page.
    with page.expect_navigation():
        page.get_by_role("link", name="次へ進む").click()
    return closed


def validate_extraction_result(result: dict, target_dates: list[date]) -> None:
    """Raise if `result` (as returned by extract_date_tables) is missing an
    entry for any date in `target_dates`.

    An empty or incomplete result means navigation silently landed on an
    unexpected page (e.g. a session/ViewState hiccup or a site layout
    change the selectors missed) without raising. Per the spec's error
    handling contract, such site-structure drift must raise and exit 1,
    not be swallowed into an empty snapshot that would overwrite the
    committed state.json baseline and cause a silent monitoring blackout.
    """
    expected = {d.isoformat() for d in target_dates}
    actual = set(result.keys())
    if expected != actual:
        missing = expected - actual
        raise RuntimeError(
            "extract_date_tables returned an incomplete result "
            f"(missing dates: {sorted(missing)}); likely a site layout "
            "change or navigation failure -- refusing to overwrite state.json"
        )


def log_raw_tcp_connectivity(host: str, port: int) -> None:
    """Best-effort diagnostic: can a plain TCP socket reach `host:port`
    right now, independent of Chromium? Distinguishes a Chromium/browser
    -specific failure from a Lambda-network-level (or site-blocking) one.
    Also logs the resolved IP(s): failures have so far always been
    correlated with which warm execution environment is handling the
    invocation (consistently failing across retries on one, then
    succeeding right after a fresh one), even after pinning Lambda's
    egress to a single static IP -- resolving to a different backend IP
    per environment (DNS round-robin + per-process resolver caching)
    would explain that pattern just as well as source-IP blocking would.
    """
    try:
        resolved = sorted({addr[4][0] for addr in socket.getaddrinfo(host, port)})
    except Exception as e:
        resolved = [f"<resolution failed: {type(e).__name__}: {e}>"]
    try:
        with socket.create_connection((host, port), timeout=10):
            pass
        print(
            f"[debug] raw TCP connect to {host}:{port} succeeded "
            f"(resolved: {resolved})",
            file=sys.stderr,
        )
    except Exception as e:
        print(
            f"[debug] raw TCP connect to {host}:{port} failed "
            f"(resolved: {resolved}): {type(e).__name__}: {e}",
            file=sys.stderr,
        )


# Every temp-dir prefix Chromium/Playwright create per launch when no
# explicit user_data_dir is given: our own HOME override dir, Playwright's
# own artifacts and Chromium-profile dirs, and Chromium's own singleton
# -socket directory. Confirmed via `ps`/`ls /tmp` inspection of a real
# launch+close cycle. All of these are normally removed on a clean
# browser.close(), but none of that cleanup runs if the process is
# SIGKILLed instead (e.g. hitting the Lambda function timeout).
_ORPHANABLE_TMP_PREFIXES = (
    "chromium-home-",
    "playwright-artifacts-",
    "playwright_chromiumdev_profile-",
    ".org.chromium.Chromium.",
)


def _cleanup_orphaned_chromium_homes() -> None:
    """Remove leftovers from a previous invocation that got killed (e.g.
    hit the Lambda function timeout) before its own cleanup could run.
    Left unchecked these accumulate across many invocations on the same
    warm Lambda container until the small ephemeral /tmp disk fills up
    entirely, and every subsequent Chromium launch then fails -- surfaced
    misleadingly as "Failed to create a ProcessSingleton" / socket
    -directory errors, with the real "No space left on device" cause
    buried lower in Chromium's own stderr spam.
    """
    base = tempfile.gettempdir()
    for name in os.listdir(base):
        if name.startswith(_ORPHANABLE_TMP_PREFIXES):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def fetch_availability(target_dates: list[date]) -> dict:
    """Launch headless Chromium, navigate, extract, and return the combined
    availability snapshot for `target_dates`.
    """
    from playwright.sync_api import sync_playwright

    if sys.platform != "darwin":
        _cleanup_orphaned_chromium_homes()

    with sync_playwright() as p, tempfile.TemporaryDirectory(
        prefix="chromium-home-"
    ) as chromium_home:
        # AWS Lambda does not officially support Chromium's normal
        # multi-process model; this is the documented working flag set for
        # running Chromium inside Lambda (see microsoft/playwright#14023 and
        # https://blog.carlosnunez.me/post/scraping-chromium-lambda-nodeless-zerostress/).
        # --single-process is the flag that actually fixes the "GPU process
        # isn't usable. Goodbye." crash; --enable-features=...InProcess keeps
        # the network service in the same process too.
        #
        # HOME must point at a fresh directory per launch: Chromium derives
        # its default profile dir from it, and Lambda reuses "warm"
        # execution environments (with /tmp persisting across invocations
        # within one), so without this every launch shares the same
        # default profile dir. If one run's Chromium doesn't exit cleanly
        # it leaves a stale SingletonLock there, and every later invocation
        # reusing that same container then fails with "Failed to create a
        # ProcessSingleton" / "Failed to create socket directory" -- this
        # is what actually happened in production.
        #
        # This intentionally stays on a plain launch() rather than
        # launch_persistent_context(): combined with --single-process,
        # launch_persistent_context crashes the browser almost immediately
        # after start (reproduced locally -- every navigation then fails
        # with the context already closed), so --user-data-dir is set
        # indirectly via HOME instead.
        browser = p.chromium.launch(headless=True) if sys.platform == "darwin" else p.chromium.launch(
            args=[
                "--headless",
                "--enable-features=NetworkService,NetworkServiceInProcess",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--single-process",
            ],
            env={"HOME": chromium_home},
        )
        page = browser.new_page()
        try:
            closed = navigate_to_availability_page(page, target_dates)
            # Closed days are successful observations with no bookable slots.
            # They are never synthesized from absent detail tables.
            if closed:
                print(f"[info] confirmed closed dates: {', '.join(sorted(closed))}")
            result = {} if closed == {d.isoformat() for d in target_dates} else extract_date_tables(page)
            for day in closed or ():
                if day in result:
                    raise RuntimeError('休館日と時間帯別空き状況が矛盾しています。')
                result[day] = {}
            validate_extraction_result(result, target_dates)
            return result
        except Exception:
            print(f"[error] fetch_availability failed at page.url = {page.url}", file=sys.stderr)
            try:
                page.screenshot(path="failure.png", full_page=True)
                print("[debug] saved screenshot to failure.png", file=sys.stderr)
            except Exception as screenshot_error:
                print(f"[debug] screenshot failed: {screenshot_error}", file=sys.stderr)
            log_raw_tcp_connectivity("resv.city.meguro.tokyo.jp", 443)
            # Control check: is this host specifically unreachable, or is
            # ALL outbound network access from this execution environment
            # broken? A well-known, highly available host succeeding while
            # the target site fails points at the site (or something in
            # front of it) blocking this Lambda specifically; both failing
            # points at a Lambda/AWS-networking-level problem instead.
            log_raw_tcp_connectivity("www.google.com", 443)
            raise
        finally:
            browser.close()
