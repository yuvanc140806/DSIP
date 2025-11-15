import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, ServiceListener, Zeroconf


SERVICE_TYPE = "_dsip._tcp.local."
TTL_SECONDS = 10


@dataclass
class Peer:
    agent_id: str
    host: str
    port: int
    capabilities: List[str] = field(default_factory=list)
    topic: str = ""
    last_seen: float = field(default_factory=lambda: time.time())


class _Listener(ServiceListener):
    def __init__(self, registry: Dict[str, Peer]):
        self.registry = registry

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        # On removal, we'll let TTL expiry clean it up
        pass

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if not info:
            return
        self._upsert(info)

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if not info:
            return
        self._upsert(info)

    def _upsert(self, info: ServiceInfo) -> None:
        props = {k.decode(): v.decode() for k, v in (info.properties or {}).items()}
        agent_id = props.get("agent_id")
        if not agent_id:
            return
        host = socket.inet_ntoa(info.addresses[0]) if info.addresses else info.server.rstrip('.')
        port = info.port
        caps = props.get("capabilities", "").split(",") if props.get("capabilities") else []
        topic = props.get("topic", "")
        self.registry[agent_id] = Peer(agent_id=agent_id, host=host, port=port, capabilities=caps, topic=topic, last_seen=time.time())


class Discovery:
    def __init__(self, agent_id: str, port: int, capabilities: Optional[List[str]] = None, topic: Optional[str] = None):
        self.agent_id = agent_id
        self.port = port
        self.capabilities = capabilities or []
        self.topic = (topic or "").strip()
        self._zc = Zeroconf(ip_version=IPVersion.V4Only)
        self._registry: Dict[str, Peer] = {}
        self._browser: Optional[ServiceBrowser] = None
        self._advertised = False
        self._lock = threading.Lock()

    def start(self):
        self._advertise()
        self._browser = ServiceBrowser(self._zc, SERVICE_TYPE, _Listener(self._registry))
        t = threading.Thread(target=self._reaper, daemon=True)
        t.start()

    def stop(self):
        try:
            self._unadvertise()
        finally:
            self._zc.close()

    def get_peers(self) -> Dict[str, Dict[str, object]]:
        with self._lock:
            peers: Dict[str, Dict[str, object]] = {}
            for aid, p in self._registry.items():
                if aid == self.agent_id:
                    continue
                if self.topic and (p.topic or "") != self.topic:
                    continue
                peers[aid] = {"host": p.host, "port": p.port, "capabilities": p.capabilities, "topic": p.topic}
            return peers

    def _advertise(self):
        hostname = socket.gethostname()
        # Determine outbound IP using UDP trick (no traffic sent)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("8.8.8.8", 80))
                addr = s.getsockname()[0]
            finally:
                s.close()
        except Exception:
            addr = socket.gethostbyname(hostname)
        props = {
            b"agent_id": self.agent_id.encode(),
            b"capabilities": ",".join(self.capabilities).encode() if self.capabilities else b"",
        }
        if self.topic:
            props[b"topic"] = self.topic.encode()
        info = ServiceInfo(
            SERVICE_TYPE,
            name=f"{self.agent_id}.{SERVICE_TYPE}",
            addresses=[socket.inet_aton(addr)],
            port=self.port,
            properties=props,
            server=f"{hostname}.local.",
        )
        self._zc.register_service(info)
        self._advertised = True

    def _unadvertise(self):
        if self._advertised:
            try:
                self._zc.unregister_all_services()
            finally:
                self._advertised = False

    def _reaper(self):
        while True:
            now = time.time()
            stale = []
            with self._lock:
                for aid, peer in list(self._registry.items()):
                    if now - peer.last_seen > TTL_SECONDS:
                        stale.append(aid)
                for aid in stale:
                    self._registry.pop(aid, None)
            time.sleep(5)
