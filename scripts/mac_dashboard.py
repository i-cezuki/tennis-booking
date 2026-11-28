"""Manage the loopback-only dashboard LaunchAgent."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LABEL = 'jp.tennis-booking.dashboard'
PLIST = Path.home() / 'Library/LaunchAgents' / f'{LABEL}.plist'
DOMAIN = f'gui/{os.getuid()}'
URL = 'http://127.0.0.1:8765'


def install():
    data = {'Label': LABEL, 'ProgramArguments': [str(Path(sys.executable).absolute()), '-u', '-m', 'src.dashboard'],
            'WorkingDirectory': str(ROOT), 'RunAtLoad': True, 'KeepAlive': True,
            'ThrottleInterval': 30, 'StandardOutPath': '/dev/null', 'StandardErrorPath': '/dev/null',
            'ProcessType': 'Background'}
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(data))
    subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(PLIST)], check=True)
    print(f'Dashboard installed: {URL}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'uninstall', 'status', 'open'])
    action = parser.parse_args().action
    if action == 'install':
        install()
    elif action == 'uninstall':
        subprocess.run(['launchctl', 'bootout', f'{DOMAIN}/{LABEL}'], check=True)
        PLIST.unlink()
    elif action == 'open':
        subprocess.run(['open', URL], check=True)
    else:
        subprocess.run(['launchctl', 'print', f'{DOMAIN}/{LABEL}'], check=True)
