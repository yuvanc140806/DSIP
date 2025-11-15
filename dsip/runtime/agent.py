import json
import os
import threading
import uuid
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, List
from http.server import BaseHTTPRequestHandler, HTTPServer

from ..models import Envelope, MessageType
from ..transport.transport import Transport
from ..discovery.zeroconf import Discovery
from ..transport.udp import MulticastReceiver, send_multicast
from .. import ledger
from ..security.hmac import sign_envelope, verify_envelope
from ..reputation import bump as rep_bump


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Agent:
    def __init__(self, agent_id: str, name: str, host: str, port: int, peers: Dict[str, Dict[str, Any]], capabilities: Optional[List[str]] = None):
        self.agent_id = agent_id
        self.name = name
        self.host = host
        self.port = port
        self.peers = peers  # {agent_id: {host, port, capabilities}}
        self._handlers: Dict[str, Callable[[Envelope], None]] = {}
        self._server = Transport(host=self.host, port=self.port, handler=self._on_message)
        self._capabilities = capabilities or []
        self._discovery: Optional[Discovery] = None
        self._mc_receiver: Optional[MulticastReceiver] = None
        self._broadcast_mode = os.getenv("DSIP_BROADCAST", "tcp").lower()
        self._hb_enabled = os.getenv("DSIP_HEARTBEAT", "1") != "0"
        self._hb_interval = int(os.getenv("DSIP_HEARTBEAT_INTERVAL", "15"))
        self._last_pong: Dict[str, float] = {}
        self._stale_sec = int(os.getenv("DSIP_STALE_SEC", "45"))
        self._gossip: Dict[str, Dict[str, Any]] = {}
        self._sec_strict = os.getenv("DSIP_SEC_STRICT", "0") == "1"
        # Reliability: track pending messages requiring ACK
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._retry_interval = int(os.getenv("DSIP_RETRY_INTERVAL", "5"))
        self._retry_max = int(os.getenv("DSIP_RETRY_MAX", "3"))
        self._retry_jitter = float(os.getenv("DSIP_RETRY_JITTER", "0.5"))  # seconds
        self._retry_backoff_max = float(os.getenv("DSIP_RETRY_BACKOFF_MAX", "30"))
        self._dlq_dir = os.path.join(os.path.dirname(__file__), "..", "..", ".dlq")
        # Idempotency/dedup store
        self._idp_ttl = int(os.getenv("DSIP_IDP_TTL", "120"))
        self._idp_store: Dict[str, float] = {}
        self._idp_dir = os.path.join(os.path.dirname(__file__), "..", "..", ".dsip_idp")
        os.makedirs(self._idp_dir, exist_ok=True)
        self._idp_path = os.path.join(self._idp_dir, f"{self.agent_id}.json")
        self._load_idp()
        # Cancellation registry (task_id -> ts)
        self._cancelled: Dict[str, float] = {}
        # Metrics & logs
        self._metrics: Dict[str, float] = {
            "messages_sent": 0,
            "messages_recv": 0,
            "acks_recv": 0,
            "naks_recv": 0,
            "retries": 0,
            "retries_exhausted": 0,
            "dlq": 0,
        }
        self._logs_dir = os.path.join(os.path.dirname(__file__), "..", "..", "logs")
        os.makedirs(self._logs_dir, exist_ok=True)
        self._metrics_port = int(os.getenv("DSIP_METRICS_PORT", str(self.port + 1000)))

        if os.getenv("DSIP_DISCOVERY", "0") == "1":
            topic = os.getenv("DSIP_TOPIC", "").strip()
            self._discovery = Discovery(agent_id=self.agent_id, port=self.port, capabilities=self._capabilities, topic=topic)
            self._discovery.start()
        # Start multicast receiver if using UDP broadcast
        if self._broadcast_mode == "udp":
            self._mc_receiver = MulticastReceiver(handler=self._on_message)
            tmc = threading.Thread(target=self._mc_receiver.serve_forever, daemon=True)
            tmc.start()
        # Start heartbeat thread
        if self._hb_enabled and self._hb_interval > 0:
            thb = threading.Thread(target=self._heartbeat_loop, daemon=True)
            thb.start()
        # Start retry thread
        trt = threading.Thread(target=self._retry_loop, daemon=True)
        trt.start()
        # Start metrics endpoint
        tmx = threading.Thread(target=self._serve_metrics, daemon=True)
        tmx.start()

    def on(self, msg_type: MessageType, handler: Callable[[Envelope], None]) -> None:
        self._handlers[msg_type] = handler

    def send(self, to_agent_id: Optional[str], msg_type: MessageType, payload: Dict[str, Any], correlation_id: Optional[str] = None, reply_to: Optional[str] = None) -> None:
        env = Envelope(
            msg_id=str(uuid.uuid4()),
            type=msg_type,
            **{"from": self.agent_id},
            to=to_agent_id,
            timestamp=now_iso(),
            correlation_id=correlation_id,
            reply_to=reply_to,
            payload=payload,
        )
        # Security: HMAC sign if key available
        try:
            env_dict = json.loads(env.model_dump_json(by_alias=True))
            sig = sign_envelope(self.agent_id, env_dict)
            if sig:
                env.signature = sig
        except Exception:
            pass
        # Ledger: record outgoing
        task_id_for_ledger = ""
        try:
            task_id_for_ledger = str(payload.get("task_id", "")) if isinstance(payload, dict) else ""
            if task_id_for_ledger:
                ledger.append(task_id_for_ledger, {
                    "direction": "out",
                    "from": self.agent_id,
                    "to": to_agent_id,
                    "type": str(msg_type),
                    "msg_id": env.msg_id,
                })
        except Exception:
            pass
        # Structured log
        try:
            logp = os.path.join(self._logs_dir, f"{self.agent_id}.jsonl")
            with open(logp, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": now_iso(),
                    "event": "send",
                    "type": str(msg_type),
                    "to": to_agent_id,
                    "msg_id": env.msg_id,
                    "correlation_id": correlation_id,
                    "task_id": task_id_for_ledger,
                }) + "\n")
        except Exception:
            pass
        # Metrics
        try:
            self._metrics["messages_sent"] += 1
        except Exception:
            pass
        # Reliability: queue for retry if requires_ack
        try:
            if isinstance(payload, dict) and payload.get("requires_ack") is True and to_agent_id:
                self._pending[env.msg_id] = {
                    "env": json.loads(env.model_dump_json(by_alias=True)),
                    "to": to_agent_id,
                    "attempts": 0,
                    "last": 0.0,
                    "next_due": time.time() + self._retry_interval,
                }
        except Exception:
            pass
        if to_agent_id is None:
            # broadcast: use discovery registry if available, else static peers
            registry = self._get_registry()
            targets = registry.items()
            # If broadcasting a task with requirements, target only capable peers when possible
            if msg_type == MessageType.TASK_BROADCAST and isinstance(payload, dict) and payload.get("requirements"):
                reqs = set(map(str, payload.get("requirements", [])))
                filtered = []
                for peer_id, info in targets:
                    caps = set(map(str, info.get("capabilities", []) or []))
                    if not caps or not reqs:
                        filtered.append((peer_id, info))
                    elif caps.intersection(reqs):
                        filtered.append((peer_id, info))
                if filtered:
                    targets = filtered
            if self._broadcast_mode == "udp":
                # Single multicast send; receivers will filter based on capabilities
                send_multicast(json.loads(env.model_dump_json(by_alias=True)))
            else:
                for peer_id, info in targets:
                    self._send_raw(info["host"], info["port"], env)
        else:
            info = self._resolve_peer(to_agent_id)
            if info:
                self._send_raw(info["host"], info["port"], env)

    def _send_raw(self, host: str, port: int, env: Envelope) -> None:
        Transport.send(host, port, json.loads(env.model_dump_json(by_alias=True)))

    def _on_message(self, obj: dict, addr):
        try:
            env = Envelope.model_validate(obj)
        except Exception:
            return
        # Metrics count
        try:
            self._metrics["messages_recv"] += 1
        except Exception:
            pass
        # Security: verify signature if strict mode
        if self._sec_strict:
            try:
                if not verify_envelope(env.from_, obj):
                    return
            except Exception:
                return
        # Ignore self-originated messages (e.g., via multicast loopback)
        if env.from_ == self.agent_id:
            return
        # Built-in PING/PONG handling
        if env.type == MessageType.PING:
            try:
                nonce = str(env.payload.get("nonce", "")) if isinstance(env.payload, dict) else ""
            except Exception:
                nonce = ""
            self.send(to_agent_id=env.from_, msg_type=MessageType.PONG, payload={"nonce": nonce}, correlation_id=env.msg_id, reply_to=self.agent_id)
            return
        if env.type == MessageType.PONG:
            self._last_pong[env.from_] = time.time()
            return
        if env.type == MessageType.HELLO:
            # respond with WELCOME and learn peer
            try:
                p = env.payload if isinstance(env.payload, dict) else {}
                aid = str(p.get("agent_id") or env.from_)
                if aid and aid != self.agent_id:
                    self._gossip[aid] = {
                        "agent_id": aid,
                        "host": p.get("host") or addr[0],
                        "port": int(p.get("port") or 0) or None,
                        "capabilities": p.get("capabilities") or [],
                    }
                self.send(to_agent_id=env.from_, msg_type=MessageType.WELCOME, payload={"ok": True})
            except Exception:
                pass
            return
        if env.type == MessageType.WELCOME:
            # nothing to do; presence ack
            return
        # NAK handling: treat as terminal failure of original message
        if env.type == MessageType.NAK:
            key = env.correlation_id or ""
            rec = self._pending.pop(key, None)
            if rec:
                try:
                    os.makedirs(self._dlq_dir, exist_ok=True)
                    dlq_path = os.path.join(self._dlq_dir, f"{self.agent_id}.jsonl")
                    with open(dlq_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"to": rec.get("to"), "env": rec.get("env"), "nak": obj.get("payload", {})}) + "\n")
                except Exception:
                    pass
            try:
                rep_bump(self.agent_id, "naks", 1)
            except Exception:
                pass
            return
        # CANCEL handling: record cancellation and notify handler if any
        if env.type == MessageType.CANCEL_TASK:
            try:
                tid = str(env.payload.get("task_id", "")) if isinstance(env.payload, dict) else ""
                if tid:
                    self._cancelled[tid] = time.time()
            except Exception:
                pass
            handler = self._handlers.get(env.type)
            if handler:
                handler(env)
            return
        # Idempotency: drop duplicates
        try:
            key = None
            if isinstance(env.payload, dict):
                key = env.payload.get("meta", {}).get("idempotency_key")
            if not key:
                key = env.msg_id
            now_ts = time.time()
            ts = float(self._idp_store.get(key) or 0.0)
            if key and now_ts - ts < self._idp_ttl:
                # duplicate -> send NAK
                try:
                    self.send(to_agent_id=env.from_, msg_type=MessageType.NAK, payload={"code": "IDP_DUP", "message": "Duplicate message"}, correlation_id=env.msg_id, reply_to=self.agent_id)
                except Exception:
                    pass
                return
            if key:
                self._idp_store[key] = now_ts
                self._save_idp()
        except Exception:
            pass
        # ACK handling
        if env.type == MessageType.ACK:
            # correlation_id of ACK points to original msg_id
            key = env.correlation_id or ""
            if key and key in self._pending:
                self._pending.pop(key, None)
            try:
                self._metrics["acks_recv"] += 1
            except Exception:
                pass
            try:
                rep_bump(self.agent_id, "acks", 1)
            except Exception:
                pass
            return
        # Ledger: record incoming
        try:
            task_id_for_ledger = str(env.payload.get("task_id", "")) if isinstance(env.payload, dict) else ""
            if task_id_for_ledger:
                ledger.append(task_id_for_ledger, {
                    "direction": "in",
                    "from": env.from_,
                    "to": env.to,
                    "type": str(env.type),
                    "msg_id": env.msg_id,
                })
        except Exception:
            pass
        # Auto-ACK if requested
        try:
            if isinstance(env.payload, dict) and env.payload.get("requires_ack") is True and env.reply_to:
                self.send(to_agent_id=env.from_, msg_type=MessageType.ACK, payload={"ok": True}, correlation_id=env.msg_id, reply_to=self.agent_id)
        except Exception:
            pass
        handler = self._handlers.get(env.type)
        if handler:
            handler(env)
        # Structured log for receive
        try:
            task_id_for_ledger = str(env.payload.get("task_id", "")) if isinstance(env.payload, dict) else ""
            logp = os.path.join(self._logs_dir, f"{self.agent_id}.jsonl")
            with open(logp, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": now_iso(),
                    "event": "recv",
                    "type": str(env.type),
                    "from": env.from_,
                    "msg_id": env.msg_id,
                    "correlation_id": env.correlation_id,
                    "task_id": task_id_for_ledger,
                }) + "\n")
        except Exception:
            pass

    def _get_registry(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        # zeroconf
        if self._discovery is not None:
            reg = self._discovery.get_peers()
            if reg:
                out.update(reg)
        # static
        for aid, info in self.peers.items():
            if aid == self.agent_id:
                continue
            out.setdefault(aid, info)
        # gossip
        for aid, info in self._gossip.items():
            if aid == self.agent_id:
                continue
            out.setdefault(aid, info)
        # soft-remove stale by PONG age
        now = time.time()
        filtered = {}
        for aid, info in out.items():
            ts = float(self._last_pong.get(aid) or 0.0)
            if ts <= 0 or (now - ts) <= max(5, self._stale_sec):
                filtered[aid] = info
        return filtered

    def _resolve_peer(self, agent_id: str) -> Optional[Dict[str, Any]]:
        if self._discovery is not None:
            reg = self._discovery.get_peers()
            if agent_id in reg:
                return reg[agent_id]
        return self.peers.get(agent_id)

    def _heartbeat_loop(self):
        while True:
            try:
                # Ping all peers and check liveness
                reg = self._get_registry()
                for aid, info in reg.items():
                    try:
                        if aid == self.agent_id:
                            continue
                        self.send(to_agent_id=aid, msg_type=MessageType.PING, payload={"nonce": str(uuid.uuid4())})
                    except Exception:
                        pass
                # Gossip: announce self
                try:
                    self.send(to_agent_id=None, msg_type=MessageType.HELLO, payload={
                        "agent_id": self.agent_id,
                        "host": self.host,
                        "port": self.port,
                        "capabilities": self._capabilities,
                    })
                except Exception:
                    pass
                # Check for stale peers
                now = time.time()
                for aid, ts in list(self._last_pong.items()):
                    if now - ts > max(5, self._stale_sec):
                        # stale entry; keep but could be reported/logged
                        pass
            except Exception:
                pass
            time.sleep(self._hb_interval)

    def _retry_loop(self):
        while True:
            try:
                now = time.time()
                # Cleanup expired idempotency/cancellations
                try:
                    for k, ts in list(self._idp_store.items()):
                        if now - float(ts) > self._idp_ttl:
                            self._idp_store.pop(k, None)
                    self._save_idp()
                    for tid, ts in list(self._cancelled.items()):
                        if now - float(ts) > 3600:
                            self._cancelled.pop(tid, None)
                except Exception:
                    pass
                for key, rec in list(self._pending.items()):
                    now = time.time()
                    attempts = int(rec.get("attempts") or 0)
                    next_due = float(rec.get("next_due") or 0.0)
                    if attempts >= self._retry_max:
                        # move to DLQ
                        try:
                            os.makedirs(self._dlq_dir, exist_ok=True)
                            dlq_path = os.path.join(self._dlq_dir, f"{self.agent_id}.jsonl")
                            with open(dlq_path, "a", encoding="utf-8") as f:
                                f.write(json.dumps({"to": rec.get("to"), "env": rec.get("env")}) + "\n")
                            self._metrics["retries_exhausted"] += 1
                            self._metrics["dlq"] += 1
                        except Exception:
                            pass
                        self._pending.pop(key, None)
                        continue
                    if now >= next_due:
                        # resend with backoff+jitter
                        rec["attempts"] = attempts + 1
                        rec["last"] = now
                        # exponential backoff bounded with jitter
                        base = max(0.1, float(self._retry_interval))
                        delay = min(self._retry_backoff_max, base * (2 ** attempts))
                        jitter = (self._retry_jitter * (0.5 - __import__('random').random())) if self._retry_jitter else 0.0
                        rec["next_due"] = now + max(0.1, delay + jitter)
                        try:
                            self._metrics["retries"] += 1
                        except Exception:
                            pass
                        to = rec.get("to")
                        env_obj = rec.get("env")
                        if to and env_obj:
                            info = self._resolve_peer(str(to))
                            if info:
                                try:
                                    Transport.send(info["host"], info["port"], env_obj)
                                except Exception:
                                    pass
            except Exception:
                pass
            time.sleep(max(1, self._retry_interval))

    def _load_idp(self) -> None:
        try:
            if os.path.exists(self._idp_path):
                with open(self._idp_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        # coerce to float timestamps
                        self._idp_store = {str(k): float(v) for k, v in data.items()}
        except Exception:
            self._idp_store = {}

    def _save_idp(self) -> None:
        try:
            with open(self._idp_path, "w", encoding="utf-8") as f:
                json.dump(self._idp_store, f)
        except Exception:
            pass

    def _serve_metrics(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self_inner):
                if self_inner.path != "/metrics":
                    self_inner.send_response(404)
                    self_inner.end_headers()
                    return
                body_lines = []
                for k, v in (self._metrics or {}).items():
                    body_lines.append(f"dsip_{k}{{agent=\"{self.agent_id}\"}} {float(v)}")
                data = ("\n".join(body_lines) + "\n").encode("utf-8")
                self_inner.send_response(200)
                self_inner.send_header("Content-Type", "text/plain; version=0.0.4")
                self_inner.send_header("Content-Length", str(len(data)))
                self_inner.end_headers()
                self_inner.wfile.write(data)
            def log_message(self_inner, format, *args):
                return
        try:
            srv = HTTPServer(("0.0.0.0", self._metrics_port), H)
            srv.serve_forever()
        except Exception:
            return

    def is_cancelled(self, task_id: str) -> bool:
        ts = float(self._cancelled.get(str(task_id)) or 0.0)
        if ts <= 0:
            return False
        return True

    def start(self) -> None:
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()

    def run_forever(self):
        self.start()
        # Block forever
        threading.Event().wait()
