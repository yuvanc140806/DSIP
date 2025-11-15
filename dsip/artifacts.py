from __future__ import annotations
import json
import hashlib
import mimetypes
from pathlib import Path
from typing import Dict, List
import os
import time

ROOT = Path(__file__).resolve().parents[1]
ART_DIR = ROOT / "artifacts"
CAS_DIR = ART_DIR / "cas"


def task_dir(task_id: str) -> Path:
    d = ART_DIR / task_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_text(task_id: str, filename: str, content: str) -> str:
    p = task_dir(task_id) / filename
    p.write_text(content, encoding="utf-8")
    return str(p)


def write_json(task_id: str, filename: str, obj: dict) -> str:
    p = task_dir(task_id) / filename
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)


def update_manifest(task_id: str, added_artifacts: List[str]) -> str:
    d = task_dir(task_id)
    manifest = d / "manifest.json"
    data: Dict[str, List[str] | List[Dict[str, str]]] = {"artifacts": []}
    if manifest.exists():
        try:
            cur = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(cur, dict) and isinstance(cur.get("artifacts"), list):
                data = cur
        except Exception:
            pass
    # Normalize to structured entries
    entries: List[Dict[str, str]] = []
    seen: set[str] = set()
    for item in data.get("artifacts", []):
        if isinstance(item, str):
            p = Path(item)
            entries.append({"path": str(item)})
            seen.add(str(item))
        elif isinstance(item, dict) and item.get("path"):
            entries.append(item)
            seen.add(str(item.get("path")))
    for a in added_artifacts:
        ap = Path(a)
        spath = str(a)
        if spath in seen:
            continue
        sha = _sha256(ap)
        meta = {
            "path": spath,
            "sha256": sha,
            "size": str(ap.stat().st_size) if ap.exists() else "0",
            "mimetype": mimetypes.guess_type(ap.name)[0] or "application/octet-stream",
            "cas": cas_store_file(ap) if sha else "",
        }
        entries.append(meta)
        seen.add(spath)
    data["artifacts"] = entries
    _atomic_write(manifest, json.dumps(data, ensure_ascii=False, indent=2))
    return str(manifest)


def _sha256(p: Path) -> str:
    try:
        h = hashlib.sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def cas_store_bytes(data: bytes) -> str:
    CAS_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(data).hexdigest()
    dest = CAS_DIR / h[:2] / h[2:]
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            dest.write_bytes(data)
        except Exception:
            return ""
    _touch(dest)
    return str(dest)


def cas_store_file(p: Path) -> str:
    try:
        data = p.read_bytes()
    except Exception:
        return ""
    return cas_store_bytes(data)


def _touch(p: Path) -> None:
    try:
        now = time.time()
        os.utime(p, (now, now))
    except Exception:
        pass


def cas_gc(ttl_days: int | None = None) -> int:
    CAS_DIR.mkdir(parents=True, exist_ok=True)
    ttl_days = int(ttl_days if ttl_days is not None else int(os.getenv("DSIP_ART_TTL_DAYS", "14")))
    ttl_sec = max(0, int(ttl_days * 86400))
    now = time.time()
    removed = 0
    for sub in CAS_DIR.glob("**/*"):
        if not sub.is_file():
            continue
        try:
            mtime = sub.stat().st_mtime
        except Exception:
            continue
        if now - mtime > ttl_sec:
            try:
                sub.unlink()
                removed += 1
            except Exception:
                pass
    # cleanup empty dirs
    for sub in sorted(CAS_DIR.glob("**/*"), reverse=True):
        if sub.is_dir():
            try:
                next(sub.iterdir())
            except StopIteration:
                try:
                    sub.rmdir()
                except Exception:
                    pass
    return removed


def _atomic_write(path: Path, text: str) -> None:
    try:
        tmp = path.with_suffix(path.suffix + ".tmp")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            path.write_text(text, encoding="utf-8")
        except Exception:
            pass
