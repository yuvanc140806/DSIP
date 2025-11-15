import json
import socket
import ssl
import os
from dataclasses import dataclass
from typing import Callable, Iterator, Optional
import threading


def encode_line(obj: dict) -> bytes:
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")


def decode_lines(buf: bytes) -> Iterator[dict]:
    for line in buf.decode("utf-8").splitlines():
        if not line:
            continue
        yield json.loads(line)


@dataclass
class JsonlClient:
    host: str
    port: int
    timeout: Optional[float] = 5.0

    def send(self, obj: dict) -> None:
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
            s.sendall(encode_line(obj))


class JsonlServer:
    def __init__(self, host: str, port: int, handler: Callable[[dict, tuple], None], backlog: int = 5):
        self.host = host
        self.port = port
        self.handler = handler
        self.backlog = backlog
        self.tls = os.getenv("DSIP_TLS", "0") == "1"
        self.cert = os.getenv("DSIP_TLS_CERT")
        self.key = os.getenv("DSIP_TLS_KEY")
        self._ssl_ctx = None
        if self.tls and self.cert and self.key:
            try:
                ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                ctx.load_cert_chain(certfile=self.cert, keyfile=self.key)
                # Optional mTLS: if DSIP_TLS_REQUIRE_CLIENT=1 and DSIP_TLS_CA provided
                if os.getenv("DSIP_TLS_REQUIRE_CLIENT", "0") == "1":
                    ca = os.getenv("DSIP_TLS_CA")
                    if ca:
                        ctx.load_verify_locations(cafile=ca)
                        ctx.verify_mode = ssl.CERT_REQUIRED
                self._ssl_ctx = ctx
            except Exception:
                self._ssl_ctx = None

    def serve_forever(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.host, self.port))
            s.listen(self.backlog)
            while True:
                conn, addr = s.accept()
                t = threading.Thread(target=self._serve_conn, args=(conn, addr), daemon=True)
                t.start()

    def _serve_conn(self, raw_conn: socket.socket, addr):
        conn = raw_conn
        if self._ssl_ctx is not None:
            try:
                conn = self._ssl_ctx.wrap_socket(raw_conn, server_side=True)
            except Exception:
                try:
                    raw_conn.close()
                except Exception:
                    pass
                return
        with conn:
            buf = b""
            while True:
                try:
                    data = conn.recv(65536)
                except Exception:
                    break
                if not data:
                    break
                buf += data
                # Process complete lines
                parts = buf.split(b"\n")
                buf = parts[-1]  # leftover partial
                for line in parts[:-1]:
                    if not line:
                        continue
                    try:
                        obj = json.loads(line.decode("utf-8"))
                    except Exception:
                        continue
                    try:
                        self.handler(obj, addr)
                    except Exception:
                        pass
