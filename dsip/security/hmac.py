import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Optional

KEY_DIR = Path(os.getenv("DSIP_KEY_DIR", Path(__file__).resolve().parents[1] / ".dsip_keys"))


def load_key(agent_id: str) -> Optional[bytes]:
    try:
        p = KEY_DIR / f"{agent_id}.key"
        if not p.exists():
            return None
        return p.read_bytes().strip()
    except Exception:
        return None


def canonical_envelope_dict(env_obj: dict) -> dict:
    # Remove signature field if present for signing
    d = dict(env_obj)
    if "signature" in d:
        d = dict(d)
        d.pop("signature", None)
    return d


def sign_envelope(agent_id: str, env_obj: dict) -> Optional[str]:
    key = load_key(agent_id)
    if not key:
        return None
    payload = json.dumps(canonical_envelope_dict(env_obj), separators=(",", ":"), sort_keys=True).encode("utf-8")
    digest = hmac.new(key, payload, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_envelope(agent_id: str, env_obj: dict) -> bool:
    sig = env_obj.get("signature")
    if not sig:
        return False
    expected = sign_envelope(agent_id, env_obj)
    if expected is None:
        return False
    try:
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False
