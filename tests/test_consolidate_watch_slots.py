"""`consolidate-watch.sh` job cap, running the real script with a fake `inotifywait` and a fast
`sleep` on PATH and a stub `consolidate-subs.py` that runs until the test releases it."""

import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "consolidate-watch.sh"

STUB = """\
import os, subprocess, sys, time
from pathlib import Path

root = Path(__file__).parent
video = Path(sys.argv[1])
held = []
for fd in os.listdir("/proc/self/fd"):
    try:
        held.append(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        pass
leaked = any(p.endswith(".lock") and "consolidate-watch-slots" in p for p in held)
with open(root / "starts", "a") as fh:
    fh.write(f"{video.name} {os.getpid()} {int(leaked)} {len(sys.stdin.read())}\\n")
# outlives the job holding its stdout and any inheritable descriptor: must not hold the slot, nor
# write into the output of the job that reuses it (it writes once the test creates the file)
subprocess.Popen(["/bin/sh", "-c", f"while :; do [ -e '{root}/straggle-{os.getpid()}' ] && "
                  "echo straggler; /bin/sleep 0.01; done"], close_fds=False)
while not (root / "release").exists():
    time.sleep(0.02)
print("done", video.name)
"""


def _wait_for(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def _lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.skipif(not shutil.which("flock"), reason="needs util-linux flock")
def test_at_most_three_jobs_run_and_the_rest_wait_their_turn(tmp_path):
    media, bindir, var = tmp_path / "media", tmp_path / "bin", tmp_path / "var"
    media.mkdir()
    bindir.mkdir()
    videos = [media / f"e{i}.mkv" for i in range(8)]
    for v in videos:
        v.write_bytes(b"x")
    for name, chunk in (("first", videos[:3]), ("second", videos[3:])):
        (tmp_path / name).write_text("".join(f"{v}|CLOSE_WRITE\n" for v in chunk))
    (tmp_path / "consolidate-subs.py").write_text(STUB)
    # The second batch is sent only once jobs are running: they must not have eaten the pipe.
    (bindir / "inotifywait").write_text(
        f'#!/bin/sh\ncat "{tmp_path}/first"\n'
        f'while [ ! -e "{tmp_path}/go" ]; do /bin/sleep 0.02; done\n'
        f'cat "{tmp_path}/second"\nexec /bin/sleep 60\n')
    (bindir / "sleep").write_text("#!/bin/sh\nexec /bin/sleep 0.05\n")
    for f in bindir.iterdir():
        f.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("VAR_")}
    env.update(PATH=f"{bindir}:{env['PATH']}", MEDIA_STACK_ROOT=str(tmp_path),
               MEDIA_ROOT=str(media), VAR_DIR=str(var))
    starts, log = tmp_path / "starts", var / "log" / "consolidate-watch.log"

    def started() -> list[str]:
        return [line.split()[0] for line in _lines(starts)]

    def logged(text: str) -> int:
        return sum(text in line for line in _lines(log))

    stop_growing = threading.Event()

    def grow(video: Path) -> None:
        with video.open("ab", buffering=0) as fh:
            while not stop_growing.wait(0.005):
                fh.write(b"x")

    writer = threading.Thread(target=grow, args=(videos[6],), daemon=True)
    watcher = subprocess.Popen(["bash", str(SCRIPT)], env=env, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait_for(lambda: len(started()) == 3, "three jobs")
        (tmp_path / "go").touch()
        _wait_for(lambda: logged("waiting for a free slot") == 5, "five waiting jobs")
        time.sleep(0.3)  # several polls of the waiting jobs
        assert sorted(started()) == ["e0.mkv", "e1.mkv", "e2.mkv"]

        videos[7].unlink()  # moved while it waited
        writer.start()  # being replaced while it waited
        killed, pid = _lines(starts)[0].split()[:2]
        os.kill(int(pid), signal.SIGKILL)
        (tmp_path / f"straggle-{pid}").touch()
        _wait_for(lambda: len(started()) == 4, "the killed job's slot to be reused")

        (tmp_path / "release").touch()
        _wait_for(lambda: logged("[video-import] done") == 5, "every other job to finish")
        _wait_for(lambda: logged("still writing, skip") == 1, "the growing file to be skipped")
        time.sleep(0.3)  # the job for the vanished file takes a slot and exits
        assert sorted(started()) == [v.name for v in videos[:6]]
        assert {v.name for v in videos[:6] if logged(f"[video-import] done {v.name}")} == {
            v.name for v in videos[:6]} - {killed}
        assert logged("waiting for a free slot") == 5
        # neither the slot descriptor nor the event pipe reaches the job
        assert {tuple(line.split()[2:]) for line in _lines(starts)} == {("0", "0")}
    finally:
        stop_growing.set()
        os.killpg(watcher.pid, signal.SIGKILL)
        watcher.wait()
