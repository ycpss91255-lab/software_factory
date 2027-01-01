from contextlib import contextmanager
import errno
import fcntl
import os
from pathlib import Path
import re
import socket
import stat
import time

import round_restart


@contextmanager
def _guard():
    root = Path("/dev/shm") / f"herdr-final-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise PermissionError(root)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield root
    finally:
        os.close(fd)


def _live(root, key):
    numbers = []
    for path in root.glob(key + ".*"):
        with path.open("rb") as record:
            try:
                fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                numbers.append(int(path.suffix[1:]))
            else:
                path.unlink()
    return sorted(numbers)


def numbers(key):
    with _guard() as root:
        return _live(root, key)


def position(state, snapshots=None):
    ticket = state.get("final_ticket") or {}
    key = ticket.get("key")
    if not key or not re.fullmatch("[0-9a-f]{64}", key):
        return None
    if snapshots is None:
        snapshots = {}
    if key not in snapshots:
        with _guard() as root:
            snapshots[key] = _live(root, key)
    live = snapshots[key]
    number = ticket["number"]
    return live.index(number) + 1 if number in live else None


def owner(key):
    address = b"\0herdr-final-" + key.encode()
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(1)
        try:
            client.connect(address)
            data = client.recv(32)
        except OSError:
            return None
        return int(data) if data.isdigit() else None


def acquire(lock, key, box, issue, pr, head, while_waiting=None):
    address = b"\0herdr-final-" + key.encode()
    identity = dict(key=key, head=head, pr=pr)
    state = round_restart.read_state(box, issue)
    old = state.get("final_ticket") or state.get("final_arrival") or {}
    with _guard() as root:
        live = _live(root, key)
        number = max(time.time_ns(), max(live, default=0) + 1)
        if all(old.get(k) == v for k, v in identity.items()) and old["number"] not in live:
            number = old["number"]
        path = root / f"{key}.{number}"
        record = path.open("xb")
        fcntl.flock(record, fcntl.LOCK_EX)
    with record:
        waiting = None
        ticket = dict(identity, number=number)
        round_restart.update_state(box, issue, remove=("active_final", "final_arrival"), final_ticket=ticket,
                                   waiting_pid=os.getpid(), waiting_for_pr=None)
        while True:
            with _guard() as root:
                if _live(root, key)[0] == number:
                    try:
                        lock.bind(address)
                    except OSError as exc:
                        if exc.errno != errno.EADDRINUSE:
                            raise
                    else:
                        lock.listen()
                        path.unlink()
                        break
            current = owner(key)
            if current != waiting:
                waiting = current
                round_restart.update_state(box, issue, waiting_for_pr=current)
            if while_waiting:
                while_waiting(number)
            time.sleep(0.2)
    round_restart.update_state(box, issue, remove=("final_ticket",), active_final=identity, final_arrival=ticket,
                               waiting_for_pr=None, waiting_pid=None)
