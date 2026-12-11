"""Synthetic listener process, importing only the client side of the D004 wire."""
import errno
import json
import os
import socket
import sys
from pathlib import Path

from mac_companion.d004_fixture_ipc import request_execution


TOOL = "companion.eda.doc_api"
NAMES = ("a.sqlite3", "a.sqlite3-wal", "a.sqlite3-shm")


def _access(path, flags):
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            return "denied"
        raise
    os.close(fd)
    return "allowed"


def main(fd, root):
    observed = {name: [_access(root / name, os.O_RDONLY), _access(root / name, os.O_RDWR)]
                for name in NAMES}
    observed["create"] = _access(root / "child-probe", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with socket.socket(fileno=fd) as channel:
        observed["result"] = request_execution(channel, TOOL, {"class_name": "Fixture"})
    observed["uid"] = os.getuid()
    print(json.dumps(observed))


if __name__ == "__main__":
    main(int(sys.argv[1]), Path(sys.argv[2]))
