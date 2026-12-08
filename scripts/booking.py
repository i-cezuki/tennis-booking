"""Configure automatic reservations. Credentials stay in macOS Keychain."""
import argparse
import getpass
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL = ROOT / '.local'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['credentials', 'status', 'enable', 'disable', 'check', 'preview'])
    parser.add_argument('--date')
    parser.add_argument('--court')
    parser.add_argument('--slot')
    args = parser.parse_args()
    from src import booking_credentials, booking_store
    if args.action == 'credentials':
        user_id = input('利用者登録番号（スポーツ）: ').strip()
        password = getpass.getpass('パスワード（画面には表示されません）: ')
        booking_credentials.save(user_id, password)
        print('Macキーチェーンに保存しました。パスワードはファイルやGitには保存していません。')
    elif args.action in ('enable', 'disable'):
        if args.action == 'enable':
            if not booking_store.settings(LOCAL).get('flow_checked_at'):
                raise RuntimeError('先に preview で内容確認画面までの遷移を検証してください。')
            booking_credentials.load()
            from src.auto_booking import check_login
            check_login(LOCAL)
        booking_store.configure(LOCAL, enabled=args.action == 'enable')
        print('自動予約: ' + ('有効' if args.action == 'enable' else '停止'))
    elif args.action == 'preview':
        if not all((args.date, args.court, args.slot)):
            parser.error('previewには--date --court --slotが必要です。')
        from src.auto_booking import session, existing_booking_dates, choose_slot, confirmation
        opening = {'date': args.date, 'court': args.court, 'slot': args.slot}
        with session() as page:
            existing_booking_dates(page)
            choose_slot(page, opening)
            fee = confirmation(page, opening)
            print(f'内容確認まで成功: {args.date} {args.court} {args.slot} / {fee:,}円。申込は押していません。')
        import time
        booking_store.record_setting(LOCAL, 'flow_checked_at', time.time())
    elif args.action == 'check':
        from src.auto_booking import check_login
        check_login(LOCAL)
        print('ログインと既存予約の確認に成功しました。申し込みは行っていません。')
    else:
        import json
        print(json.dumps(booking_store.calendar(LOCAL), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
