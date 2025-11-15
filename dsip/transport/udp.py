import json
import socket
import struct
import threading
from typing import Callable


MULTICAST_GROUP = "239.255.123.45"
MULTICAST_PORT = 9191


def send_multicast(obj: dict, group: str = MULTICAST_GROUP, port: int = MULTICAST_PORT) -> None:
    data = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        # Set TTL to 1 (stay on local network)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.sendto(data, (group, port))
    finally:
        sock.close()


class MulticastReceiver:
    def __init__(self, handler: Callable[[dict, tuple], None], group: str = MULTICAST_GROUP, port: int = MULTICAST_PORT):
        self.group = group
        self.port = port
        self.handler = handler
        self._stop = threading.Event()

    def serve_forever(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("", self.port))
            except OSError:
                sock.bind(("0.0.0.0", self.port))
            mreq = struct.pack("4sl", socket.inet_aton(self.group), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            while not self._stop.is_set():
                data, addr = sock.recvfrom(65536)
                for line in data.decode("utf-8", errors="ignore").splitlines():
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    self.handler(obj, addr)
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def stop(self):
        self._stop.set()
