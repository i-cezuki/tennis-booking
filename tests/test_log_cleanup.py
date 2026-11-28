import os

from src import log_cleanup


def test_output_rotation_is_bounded_and_preserves_open_handle(tmp_path, monkeypatch):
    monkeypatch.setattr(log_cleanup, "MAX_BYTES", 8)
    path = tmp_path / "stderr.log"
    with path.open("ab") as writer:
        inode = path.stat().st_ino
        for _ in range(5):
            writer.write(b"0123456789")
            writer.flush()
            log_cleanup.cleanup_logs(tmp_path)
            assert path.stat().st_ino == inode
            assert path.stat().st_size == 0
        writer.write(b"new")
    assert path.read_bytes() == b"new"
    assert (tmp_path / "stderr.log.1").read_bytes() == b"23456789"
    assert not (tmp_path / "stderr.log.4").exists()


def test_old_archives_deleted_but_current_logs_and_state_kept(tmp_path):
    for name in ("watch.log.1", "stdout.log.2", "stderr.log.3", "watch.log", "state.json"):
        path = tmp_path / name
        path.write_text("keep current")
        os.utime(path, (1, 1))
    log_cleanup.cleanup_logs(tmp_path, now=40 * 86400)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json", "watch.log"]


def test_small_output_is_kept(tmp_path):
    path = tmp_path / "stdout.log"
    path.write_text("recent error")
    log_cleanup.cleanup_logs(tmp_path)
    assert path.read_text() == "recent error"
    assert not (tmp_path / "stdout.log.1").exists()
