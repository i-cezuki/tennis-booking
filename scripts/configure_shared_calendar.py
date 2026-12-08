"""Configure the private shared calendar via hidden stdin, not shell arguments."""
import json
import os
from pathlib import Path
import sys
import termios
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import booking_store, shared_calendar
from src.booking_credentials import backend
from src.dates import today_jst


def main():
    original = None
    if sys.stdin.isatty():
        original = termios.tcgetattr(sys.stdin.fileno())
        hidden = termios.tcgetattr(sys.stdin.fileno())
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, hidden)
    print('Ready for private connection JSON (input is hidden).', flush=True)
    try:
        connection = json.loads(sys.stdin.readline())
    finally:
        if original is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, original)
    url = connection['url']
    if urlsplit(url).scheme != 'https' or urlsplit(url).query or urlsplit(url).fragment:
        raise ValueError('HTTPS Site URL required')
    local = ROOT / '.local'
    headers = {'OAI-Sites-Authorization': 'Bearer ' + connection['dispatch_token'],
               'X-Courtwatch-Agent': connection['agent_key']}
    with booking_store.submission_guard(local):
        days = [day for day in booking_store.calendar(local)['blocked_dates'] if day >= today_jst().isoformat()]
        try:
            response = requests.post(url.rstrip('/') + '/api/agent', headers=headers,
                                     json={'action': 'seed', 'days': days}, timeout=15, allow_redirects=False)
            if response.status_code != 200:
                raise RuntimeError(f'Could not seed calendar (HTTP {response.status_code})')
        except requests.RequestException:
            raise RuntimeError('共有予定表に接続できません。既存のMac設定は変更していません。') from None
        backend().set_password(shared_calendar.SERVICE, shared_calendar.ACCOUNT, json.dumps(connection))
        temp = local / 'shared-calendar.json.tmp'
        temp.write_text(json.dumps({'enabled': True, 'url': url}))
        os.replace(temp, local / 'shared-calendar.json')
        shared_calendar.sync(local, guarded=True)
    shared_calendar.heartbeat(local)
    print('Shared calendar connected; existing NG dates preserved. Credentials saved in Mac Keychain.', flush=True)


if __name__ == '__main__':
    main()
