"""Prepare/check/install the Mac watcher. Run with the project venv Python."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL = ROOT / ".local"
LABEL = "jp.tennis-booking.watcher"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
DOMAIN = f"gui/{os.getuid()}"


def aws(*args):
    return subprocess.check_output(["aws", *args, "--region", "ap-northeast-1", "--output", "json"])


def prepare():
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    account = json.loads(aws("sts", "get-caller-identity"))["Account"]
    bucket = f"meguro-tennis-watcher-state-{account}"
    result = json.loads(aws("ssm", "get-parameter", "--name",
                          "/meguro-tennis-watcher/discord_webhook_url", "--with-decryption"))
    path = LOCAL / "config.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump({"webhook_url": result["Parameter"]["Value"], "bucket": bucket}, file)
    os.chmod(path, 0o600)
    aws("s3api", "get-object", "--bucket", bucket, "--key", "state.json", str(LOCAL / "state.json"))
    print("Downloaded current state and saved Discord configuration (not displayed).")


def check():
    # No notifications and no changes to the live baseline.
    from src.dates import weekend_and_holiday_dates_in_range, today_jst
    from src.scraper import fetch_availability
    os.chdir(LOCAL)
    result = fetch_availability(weekend_and_holiday_dates_in_range(today_jst(), 14))
    (LOCAL / "check.json").write_text(json.dumps(result, ensure_ascii=False))
    print(f"Successfully fetched {len(result)} dates; no notification sent.")


def install():
    if not (LOCAL / "config.json").exists() or not (LOCAL / "state.json").exists():
        raise RuntimeError("Run prepare first")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    data = {"Label": LABEL, "ProgramArguments": [str(Path(sys.executable).absolute()), "-u", "-m", "src.local_watch"],
            "WorkingDirectory": str(ROOT), "StartInterval": 180, "RunAtLoad": True,
            "StandardOutPath": str(LOCAL / "stdout.log"),
            "StandardErrorPath": str(LOCAL / "stderr.log"), "ProcessType": "Background"}
    PLIST.write_bytes(plistlib.dumps(data))
    subprocess.run(["launchctl", "bootstrap", DOMAIN, str(PLIST)], check=True)
    print(f"Installed {PLIST}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "check", "install", "uninstall", "status"])
    action = parser.parse_args().action
    if action in ("prepare", "check", "install"):
        globals()[action]()
    elif action == "uninstall":
        subprocess.run(["launchctl", "bootout", f"{DOMAIN}/{LABEL}"], check=True)
        PLIST.unlink()
    else:
        subprocess.run(["launchctl", "print", f"{DOMAIN}/{LABEL}"], check=True)
