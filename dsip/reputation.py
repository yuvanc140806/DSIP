import json
from pathlib import Path
from typing import Dict
import time
import os

_STORE = Path(__file__).resolve().parents[1] / ".dsip_reputation.json"


def _load() -> Dict[str, dict]:
    if _STORE.exists():
        try:
            return json.loads(_STORE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save(data: Dict[str, dict]) -> None:
    _STORE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def bump(agent_id: str, key: str, amount: int = 1, capability: str | None = None) -> None:
    db = _load()
    rec = db.setdefault(agent_id, {})
    # Back-compat global counters
    g = rec.setdefault("global", {}) if isinstance(rec, dict) else rec
    g[key] = int(g.get(key, 0)) + int(amount)
    # Per-capability bucket
    if capability:
        caps = rec.setdefault("caps", {})
        caprec = caps.setdefault(capability, {})
        caprec[key] = int(caprec.get(key, 0)) + int(amount)
    # update timestamp for decay bookkeeping
    rec["last_ts"] = int(time.time())
    db[agent_id] = rec
    _save(db)


def get(agent_id: str) -> Dict[str, int]:
    db = _load()
    rec = db.get(agent_id, {})
    if not isinstance(rec, dict):
        return {k: int(v) for k, v in rec.items()}
    g = rec.get("global", {})
    return {k: int(v) for k, v in g.items()}


def _raw_score(counter: Dict[str, int]) -> float:
    bids = int(counter.get("bids", 0))
    submits = int(counter.get("submits", 0))
    verify = int(counter.get("verify_performed", 0))
    acks = int(counter.get("acks", 0))
    naks = int(counter.get("naks", 0))
    cancels = int(counter.get("cancels", 0))
    lease_exp = int(counter.get("lease_expired", 0))
    vpass = int(counter.get("verify_pass", 0))
    vfail = int(counter.get("verify_fail", 0))
    vcorr = int(counter.get("verify_correct", 0))
    vwrong = int(counter.get("verify_wrong", 0))
    # rewards vs penalties
    raw = (
        0.1 * bids
        + 1.0 * submits
        + 0.3 * verify
        + 0.2 * acks
        + 0.7 * vpass
        + 0.4 * vcorr
        - 0.7 * naks
        - 0.5 * cancels
        - 0.4 * lease_exp
        - 0.6 * vfail
        - 0.5 * vwrong
    )
    return float(raw)


def _decay(value: float, last_ts: int, now_ts: int, halflife_sec: int) -> float:
    if value <= 0:
        return value
    dt = max(0, now_ts - int(last_ts or now_ts))
    if halflife_sec <= 0:
        return value
    # exponential decay: v * 0.5^(dt/halflife)
    return float(value * (0.5 ** (dt / float(halflife_sec))))


def score(agent_id: str, capability: str | None = None) -> float:
    db = _load()
    rec = db.get(agent_id, {})
    if not isinstance(rec, dict):
        counter = {k: int(v) for k, v in rec.items()}
        last_ts = int(time.time())
    else:
        if capability:
            counter = {k: int(v) for k, v in rec.get("caps", {}).get(capability, {}).items()}
        else:
            counter = {k: int(v) for k, v in rec.get("global", {}).items()}
        last_ts = int(rec.get("last_ts", time.time()))
    raw = _raw_score(counter)
    halflife = int(os.getenv("DSIP_REP_HALFLIFE", "86400"))
    decayed = _decay(raw, last_ts, int(time.time()), halflife)
    # Normalize to [0,1] with soft cap
    norm_div = float(os.getenv("DSIP_REP_NORM", "20.0"))
    norm = decayed / max(1e-6, norm_div)
    if norm < 0:
        return 0.0
    if norm > 1:
        return 1.0
    return float(norm)
