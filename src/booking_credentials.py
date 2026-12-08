"""Use only the native macOS Keychain; never fall back to plaintext."""
import json
import sys

SERVICE = 'jp.tennis-booking.meguro'
ACCOUNT = 'sports-login'


def backend():
    if sys.platform != 'darwin':
        raise RuntimeError('自動予約の認証情報はmacOSキーチェーンを使用します。')
    try:
        from keyring.backends.macOS import Keyring
    except ImportError:
        raise RuntimeError('keyringが未インストールです。requirements-mac.txtをインストールしてください。') from None
    return Keyring()


def load():
    value = backend().get_password(SERVICE, ACCOUNT)
    if not value:
        raise RuntimeError('キーチェーンに予約サイトのログイン情報がありません。')
    data = json.loads(value)
    if not data.get('user_id') or not data.get('password'):
        raise RuntimeError('キーチェーンのログイン設定を確認してください。')
    return data


def save(user_id, password):
    if not user_id or not password:
        raise ValueError('利用者登録番号とパスワードが必要です。')
    backend().set_password(SERVICE, ACCOUNT, json.dumps({'user_id': user_id, 'password': password}))
