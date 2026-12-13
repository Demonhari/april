"""One browser request per invocation. Only forward locally to the active APRIL process."""
import json
import os
from pathlib import Path
import socket
import stat
import struct
import sys


def receive(stream, limit):
    size, = struct.unpack("=I", stream.read(4))
    if not 0 < size <= limit:
        raise ValueError()
    data = stream.read(size)
    if len(data) != size:
        raise EOFError()
    return data


def request():
    manifest = json.loads(Path(__file__).with_suffix(".json").read_text())
    if len(sys.argv) < 2 or [sys.argv[1]] != manifest["allowed_origins"]:
        raise ValueError()
    data = receive(sys.stdin.buffer, 50000)
    root = Path.home()/".april-sidechat"
    endpoint = root/"app.sock"
    for path, expected in ((root,stat.S_ISDIR),(endpoint,stat.S_ISSOCK)):
        info = path.lstat()
        if not expected(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError()
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(120)
        conn.connect(str(endpoint))
        conn.sendall(struct.pack("=I", len(data)) + data)
        with conn.makefile("rb") as reply:
            return receive(reply, 200000)


if __name__ == "__main__":
    try:
        result = request()
    except Exception:
        result = b'{"error":"Check the APRIL side chat connection and saved chats before retrying."}'
    sys.stdout.buffer.write(struct.pack("=I",len(result))+result)
