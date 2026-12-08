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
import time
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo
from src.log_cleanup import cleanup_logs
from src import run_history
from src.schedule import is_active_hour

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"


class LogWriter:
    def __init__(self):
        self.lines = []
        self.size = 0

    def write(self, message):
        if message.strip():
            logging.info(message.rstrip())
            # Retain bounded run-specific output for the dashboard.
            clean = run_history.redact(message).rstrip() + '\n'
            self.lines.append(clean)
            self.size += len(clean)
            while self.size > run_history.LOG_LIMIT and len(self.lines) > 1:
                self.size -= len(self.lines.pop(0))
        return len(message)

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
        if not is_active_hour(datetime.now(ZoneInfo("Asia/Tokyo")).hour):
            return
        handler = RotatingFileHandler(LOCAL / "watch.log", maxBytes=2_000_000, backupCount=5)
        logging.basicConfig(handlers=[handler], level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s", force=True)
        def timeout(signum, frame):
            raise TimeoutError("Polling exceeded 150 seconds")
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(150)
        started = time.monotonic()
        writer = LogWriter()
        run_id = None
        error = None
        try:
            try:
                run_id = run_history.start(LOCAL)
            except Exception:
                logging.exception("Could not record execution start")
            config = json.loads((LOCAL / "config.json").read_text())
            os.environ.pop("DISCORD_WEBHOOK_SSM_PARAM", None)
            os.environ.update(STATE_BACKEND="local", STATE_PATH=str(LOCAL / "state.json"),
                              BOOKING_LOCAL_DIR=str(LOCAL),
                              DISCORD_WEBHOOK_URL=config["webhook_url"])
            if not (LOCAL / "state.json").exists():
                raise RuntimeError("Missing state: prepare migration before enabling polling")
            # Keep Chromium temporary files isolated from other applications.
            temp = LOCAL / "tmp"
            temp.mkdir(exist_ok=True)
            os.environ["TMPDIR"] = str(temp)
            os.chdir(LOCAL)
            from src.main import main
            with redirect_stdout(writer), redirect_stderr(writer):
                main()
            (LOCAL / "last_success").write_text(datetime.now(ZoneInfo("Asia/Tokyo")).isoformat())
            logging.info("Polling succeeded")
        except Exception:
            error = traceback.format_exc()
            logging.exception("Polling failed")
            # The traceback is already in the rotating log; do not grow
            # launchd's unrotated stderr file on every failed polling run.
            raise SystemExit(1)
        finally:
            signal.alarm(0)
            if run_id is not None:
                try:
                    run_history.finish(LOCAL, run_id, time.monotonic() - started,
                                       ''.join(writer.lines), error)
                except Exception:
                    logging.exception("Could not record execution result")


if __name__ == "__main__":
    run()
