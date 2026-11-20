"""Tiny TCP->Unix-socket byte relay that runs INSIDE the network-less sandbox.

The sandbox has its own empty network namespace (only its private loopback).  OpenCode talks
HTTP to ``127.0.0.1:<port>`` inside that namespace; this relay pipes the bytes to the mounted
gateway socket.  It has no knowledge of HTTP and cannot reach anything else.  Stdlib only; run
with ``python -I``.
"""

import socket
import sys
import threading
from pathlib import Path


def pump(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def handle(client, uds_path):
    try:
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        up.connect(uds_path)
    except OSError:
        client.close()
        return
    threading.Thread(target=pump, args=(client, up), daemon=True).start()
    pump(up, client)
    client.close()
    up.close()


def main():
    port, uds_path, ready = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(64)
    Path(ready).write_text("ready\n")
    while True:
        c, _ = srv.accept()
        threading.Thread(target=handle, args=(c, uds_path), daemon=True).start()


if __name__ == "__main__":
    main()
