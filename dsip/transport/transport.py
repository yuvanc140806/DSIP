import os
import ssl
from typing import Callable, Dict, Tuple
import socket
import json
import threading
import time

from .jsonl import JsonlClient, JsonlServer


class Transport:
    def __init__(self, host: str, port: int, handler: Callable[[dict, tuple], None]):
        self._tls = os.getenv("DSIP_TLS", "0") == "1"
        self._cert = os.getenv("DSIP_TLS_CERT")
        self._key = os.getenv("DSIP_TLS_KEY")
        if self._tls and self._cert and self._key:
            # Fallback to plain JSONL server; TLS server wrapper could be added later if needed.
            # For now, TLS is applied on client side when sending; server remains plain for simplicity.
            pass
        self._server = JsonlServer(host=host, port=port, handler=handler)

    def serve_forever(self) -> None:
        self._server.serve_forever()

    # --- Connection pool ---
    _POOL: Dict[Tuple[str, int, bool], dict] = {}
    _LOCK = threading.Lock()
    _IDLE_SEC = float(os.getenv("DSIP_CONN_IDLE_SEC", "60"))

    @classmethod
    def _get_conn(cls, host: str, port: int, tls: bool):
        key = (host, port, tls)
        with cls._LOCK:
            rec = cls._POOL.get(key)
            if rec is None:
                rec = {"sock": None, "lock": threading.Lock(), "last": 0.0}
                cls._POOL[key] = rec
        return rec

    @classmethod
    def _ensure_connected(cls, rec, host: str, port: int, tls: bool):
        # Reconnect if missing or idle-expired
        sock = rec.get("sock")
        now = time.time()
        if sock is not None and cls._IDLE_SEC > 0 and (now - float(rec.get("last") or 0.0) > cls._IDLE_SEC):
            try:
                sock.close()
            except Exception:
                pass
            rec["sock"] = None
            sock = None
        if sock is not None:
            return sock
        # Create new socket
        base = socket.create_connection((host, port), timeout=5.0)
        if tls:
            ctx = ssl.create_default_context()
            cert = os.getenv("DSIP_TLS_CERT")
            key = os.getenv("DSIP_TLS_KEY")
            if cert and key:
                try:
                    ctx.load_cert_chain(certfile=cert, keyfile=key)
                except Exception:
                    pass
            try:
                sock = ctx.wrap_socket(base, server_hostname=host)
            except Exception:
                try:
                    base.close()
                except Exception:
                    pass
                raise
        else:
            sock = base
        rec["sock"] = sock
        rec["last"] = now
        return sock

    @staticmethod
    def send(host: str, port: int, obj: dict) -> None:
        tls = os.getenv("DSIP_TLS", "0") == "1"
        data = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        rec = Transport._get_conn(host, port, tls)
        lock = rec["lock"]
        with lock:
            try:
                sock = Transport._ensure_connected(rec, host, port, tls)
                sock.sendall(data)
                rec["last"] = time.time()
                return
            except Exception:
                # attempt one reconnect and retry
                try:
                    s = rec.get("sock")
                    if s is not None:
                        s.close()
                except Exception:
                    pass
                rec["sock"] = None
                try:
                    sock = Transport._ensure_connected(rec, host, port, tls)
                    sock.sendall(data)
                    rec["last"] = time.time()
                    return
                except Exception:
                    # final failure; drop
                    return

    @classmethod
    def close_all(cls):
        with cls._LOCK:
            for rec in cls._POOL.values():
                try:
                    s = rec.get("sock")
                    if s is not None:
                        s.close()
                except Exception:
                    pass
            cls._POOL.clear()
