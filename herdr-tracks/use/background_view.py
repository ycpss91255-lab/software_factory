import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

HEADLESS = (120, 40)
CLIENT = (240, 72)
START_S = 5
STOP_S = 5
READ_S = 0.05
CHECK_S = 1
DROPPED = ("GH_TOKEN", "GITHUB_TOKEN")


def _pause():
    threading.Event().wait(READ_S)


def _folder(box):
    return Path(box).resolve() / "background-view"


def _lock(path, flags):
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | flags)
    except BlockingIOError:
        stream.close()
        return None
    return stream


def _running(folder):
    if not (folder / "holder.lock").exists():
        return False
    lock = _lock(folder / "holder.lock", fcntl.LOCK_NB)
    if lock is None:
        return True
    lock.close()
    return False


def _saved(folder):
    try:
        return tuple(json.loads((folder / "size.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def _stop(folder):
    (folder / "wanted").unlink(missing_ok=True)
    (folder / "size.json").unlink(missing_ok=True)
    end = time.monotonic() + STOP_S
    while _running(folder) and time.monotonic() < end:
        _pause()


def _start(folder, read, least):
    (folder / "wanted").touch()
    subprocess.run([sys.executable, "-I", os.path.abspath(__file__), str(folder.parent)], cwd="/", check=False,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   start_new_session=True)
    last, end = HEADLESS, time.monotonic() + START_S
    while _running(folder) and time.monotonic() < end:
        size = read()
        if size == last and size != HEADLESS:
            if size[0] >= least[0] and size[1] >= least[1]:
                (folder / "size.json").write_text(json.dumps(size), encoding="utf-8")
                return
            break
        last = size
        _pause()
    _stop(folder)


def fit(box, read, least):
    folder = _folder(box)
    if read() != HEADLESS and not _running(folder):
        return
    folder.mkdir(parents=True, exist_ok=True)
    with _lock(folder / "fit.lock", 0):
        size = read()
        if _running(folder):
            if size == _saved(folder):
                return
            _stop(folder)
            size = read()
        if size == HEADLESS:
            _start(folder, read, least)


def _client_env(folder):
    env = {k: v for k, v in os.environ.items()
           if k not in DROPPED and (not k.startswith("HERDR_") or k == "HERDR_SOCKET_PATH")}
    env.update(XDG_STATE_HOME=str(folder / "state"), TERM="xterm-256color")
    return env


def _wanted(folder):
    return (folder / "wanted").exists() and any(folder.parent.glob("team-*.layout.json"))


def _end(pid, master):
    os.kill(pid, signal.SIGTERM)
    os.close(master)
    end = time.monotonic() + STOP_S / 2
    while time.monotonic() < end:
        if os.waitpid(pid, os.WNOHANG)[0]:
            return
        _pause()
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)


def _hold(folder):
    if not _wanted(folder):
        return
    pid, master = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", CLIENT[1], CLIENT[0], 0, 0))
            os.execvpe("herdr", ["herdr"], _client_env(folder))
        finally:
            os._exit(127)
    check = time.monotonic() + CHECK_S
    try:
        while True:
            if select.select([master], [], [], CHECK_S)[0] and not os.read(master, 65536):
                break
            if time.monotonic() >= check:
                if not _wanted(folder):
                    break
                check = time.monotonic() + CHECK_S
    except OSError:
        pass
    finally:
        _end(pid, master)


def main(box):
    folder = _folder(box)
    lock = _lock(folder / "holder.lock", fcntl.LOCK_NB)
    if lock is None:
        return
    if os.fork():
        os._exit(0)
    with lock:
        _hold(folder)


if __name__ == "__main__":
    main(sys.argv[1])
