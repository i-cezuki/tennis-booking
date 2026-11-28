"""One isolated macOS polling run, invoked by launchd."""
import fcntl
from contextlib import redirect_stdout, redirect_stderr
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from src.log_cleanup import cleanup_logs

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"


class LogWriter:
    def write(self, message):
        if message.strip():
            logging.info(message.rstrip())

    def flush(self):
        pass


def run():
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    with (LOCAL / "watch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        cleanup_logs(LOCAL)
        if not 7 <= datetime.now(ZoneInfo("Asia/Tokyo")).hour <= 23:
            return
        handler = RotatingFileHandler(LOCAL / "watch.log", maxBytes=2_000_000, backupCount=5)
        logging.basicConfig(handlers=[handler], level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s", force=True)
        def timeout(signum, frame):
            raise TimeoutError("Polling exceeded 150 seconds")
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(150)
        try:
            config = json.loads((LOCAL / "config.json").read_text())
            os.environ.pop("DISCORD_WEBHOOK_SSM_PARAM", None)
            os.environ.update(STATE_BACKEND="local", STATE_PATH=str(LOCAL / "state.json"),
                              DISCORD_WEBHOOK_URL=config["webhook_url"])
            if not (LOCAL / "state.json").exists():
                raise RuntimeError("Missing state: prepare migration before enabling polling")
            # Keep Chromium temporary files isolated from other applications.
            temp = LOCAL / "tmp"
            temp.mkdir(exist_ok=True)
            os.environ["TMPDIR"] = str(temp)
            os.chdir(LOCAL)
            from src.main import main
            with redirect_stdout(LogWriter()), redirect_stderr(LogWriter()):
                main()
            (LOCAL / "last_success").write_text(datetime.now(ZoneInfo("Asia/Tokyo")).isoformat())
            logging.info("Polling succeeded")
        except Exception:
            logging.exception("Polling failed")
            # The traceback is already in the rotating log; do not grow
            # launchd's unrotated stderr file on every failed polling run.
            raise SystemExit(1)
        finally:
            signal.alarm(0)


if __name__ == "__main__":
    run()
