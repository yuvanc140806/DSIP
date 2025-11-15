import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from .artifacts import task_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def append(task_id: str, entry: Dict[str, Any]) -> str:
    d = task_dir(task_id)
    p = d / "ledger.jsonl"
    payload = dict(entry)
    if "ts" not in payload:
        payload["ts"] = _now()
    if "task_id" not in payload:
        payload["task_id"] = task_id
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return str(p)
