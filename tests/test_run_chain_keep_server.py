"""P2-8：run_chain.sh --keep-server 不得删除服务的临时数据库和数据。"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path


def _cleanup_src() -> str:
    script = (
        Path(__file__).resolve().parents[1]
        / ".claude"
        / "skills"
        / "verify-loop"
        / "scripts"
        / "run_chain.sh"
    )
    lines = script.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("cleanup() {"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
    return "\n".join(lines[start : end + 1])


def _run_cleanup(tmp_path: Path, keep_server: str) -> tuple[Path, int]:
    tmpd = tmp_path / "tmpd"
    (tmpd / "data").mkdir(parents=True)
    (tmpd / "chain.db").write_bytes(b"fake-db")
    log = tmp_path / "uvicorn.log"
    log.write_text("")
    pid_file = tmp_path / "server.pid"
    harness = "\n".join(
        [
            f'TMPD="{tmpd}"',
            f'LOG="{log}"',
            f'KEEP_SERVER="{keep_server}"',
            "sleep 60 &",
            "SERVER_PID=$!",
            f'echo "$SERVER_PID" > "{pid_file}"',
            _cleanup_src(),
            "trap cleanup EXIT",
            "exit 0",
        ]
    )
    subprocess.run(["bash", "-c", harness], check=True, timeout=30)
    pid = int(pid_file.read_text(encoding="utf-8").strip())
    return tmpd, pid


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_keep_server_preserves_tmpd_and_server(tmp_path: Path) -> None:
    tmpd, pid = _run_cleanup(tmp_path, "1")
    try:
        assert (tmpd / "chain.db").exists()
        assert (tmpd / "data").is_dir()
        assert _alive(pid)
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_stop_server_cleans_tmpd(tmp_path: Path) -> None:
    tmpd, pid = _run_cleanup(tmp_path, "0")
    assert not tmpd.exists()
    assert not _alive(pid)
