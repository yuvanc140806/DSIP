import argparse
import json
import sys
from pathlib import Path
from typing import Dict, Any
import urllib.request
import urllib.error
import os

# Local modules
ROOT = Path(__file__).resolve().parents[1]
PEERS_PATH = ROOT / "peers.json"
DLQ_DIR = ROOT / ".dlq"
IDP_DIR = ROOT / ".dsip_idp"


def load_peers() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(PEERS_PATH.read_text(encoding="utf-8"))
        return {v["agent_id"]: v for v in data.values()}
    except Exception:
        return {}


def cmd_peers(args: argparse.Namespace) -> int:
    peers = load_peers()
    if not peers:
        print("No peers found")
        return 1
    for aid, info in peers.items():
        caps = ",".join(info.get("capabilities", []))
        print(f"{aid}\t{info.get('host')}:{info.get('port')}\t[{caps}]")
    return 0


def cmd_rep_show(args: argparse.Namespace) -> int:
    from dsip.reputation import get, score
    peers = load_peers()
    target = args.agent
    if target == "all":
        for aid in peers.keys():
            sc = score(aid, capability=args.capability)
            print(f"{aid}\tscore={sc:.3f}\tcap={args.capability or '-'}\tcounters={get(aid)}")
        return 0
    if target not in peers:
        print(f"Unknown agent: {target}", file=sys.stderr)
        return 2
    sc = score(target, capability=args.capability)
    print(f"{target}\tscore={sc:.3f}\tcap={args.capability or '-'}\tcounters={get(target)}")
    return 0


def cmd_rep_bump(args: argparse.Namespace) -> int:
    from dsip.reputation import bump
    bump(args.agent, args.key, amount=int(args.amount), capability=args.capability)
    print("OK")
    return 0


def cmd_cas_gc(args: argparse.Namespace) -> int:
    from dsip.artifacts import cas_gc
    removed = cas_gc(ttl_days=args.ttl_days)
    print(f"Removed {removed} CAS objects older than {args.ttl_days} days")
    return 0


def _metrics_url(host: str, port: int) -> str:
    # Metrics default to agent_port + 1000
    return f"http://{host}:{port + 1000}/metrics"


def cmd_metrics_scrape(args: argparse.Namespace) -> int:
    peers = load_peers()
    targets = [args.agent] if args.agent and args.agent != "all" else list(peers.keys())
    rc = 0
    for aid in targets:
        info = peers.get(aid)
        if not info:
            print(f"Unknown agent: {aid}", file=sys.stderr)
            rc = 2
            continue
        url = _metrics_url(info.get("host"), int(info.get("port")))
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            print(f"### {aid} {url}")
            print(body.rstrip())
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"### {aid} {url}")
            print(f"ERROR: {e}")
            rc = 3
    return rc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsipctl", description="DSIP control CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("peers", help="List peers")
    sp.set_defaults(func=cmd_peers)

    sp = sub.add_parser("rep", help="Reputation operations")
    subrep = sp.add_subparsers(dest="rep_cmd", required=True)

    sp_show = subrep.add_parser("show", help="Show score and counters")
    sp_show.add_argument("agent", help="Agent id or 'all'")
    sp_show.add_argument("--capability", default=None, help="Optional capability for per-cap score")
    sp_show.set_defaults(func=cmd_rep_show)

    sp_bump = subrep.add_parser("bump", help="Bump a counter")
    sp_bump.add_argument("agent")
    sp_bump.add_argument("key")
    sp_bump.add_argument("amount")
    sp_bump.add_argument("--capability", default=None)
    sp_bump.set_defaults(func=cmd_rep_bump)

    sp = sub.add_parser("cas", help="Content-addressed storage ops")
    subcas = sp.add_subparsers(dest="cas_cmd", required=True)

    sp_gc = subcas.add_parser("gc", help="Garbage-collect old CAS objects")
    sp_gc.add_argument("--ttl-days", type=int, default=14)
    sp_gc.set_defaults(func=cmd_cas_gc)

    sp = sub.add_parser("metrics", help="Metrics operations")
    subm = sp.add_subparsers(dest="metrics_cmd", required=True)

    sp_scrape = subm.add_parser("scrape", help="Fetch Prometheus metrics")
    sp_scrape.add_argument("agent", nargs="?", default="all")
    sp_scrape.set_defaults(func=cmd_metrics_scrape)

    sp = sub.add_parser("dlq", help="Dead-letter queue operations")
    subdlq = sp.add_subparsers(dest="dlq_cmd", required=True)

    def _dlq_path(agent: str) -> Path:
        return DLQ_DIR / f"{agent}.jsonl"

    def cmd_dlq_list(args: argparse.Namespace) -> int:
        agents = [args.agent] if args.agent != "all" else [p for p in load_peers().keys()]
        for a in agents:
            path = _dlq_path(a)
            print(f"### DLQ {a} -> {path}")
            if not path.exists():
                print("(empty)")
                continue
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    print(line)
            except Exception as e:
                print(f"ERROR: {e}")
        return 0

    def cmd_dlq_replay(args: argparse.Namespace) -> int:
        from dsip.transport.transport import Transport
        peers = load_peers()
        target = args.agent
        path = _dlq_path(target)
        if not path.exists():
            print("No DLQ file for agent", target)
            return 1
        count = 0
        new_lines = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if args.max and count >= args.max:
                    new_lines.append(line)
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                to = str(obj.get("to"))
                env = obj.get("env")
                if not to or not isinstance(env, dict):
                    new_lines.append(line)
                    continue
                info = peers.get(to)
                if not info:
                    print(f"Unknown peer {to}; leaving in DLQ")
                    new_lines.append(line)
                    continue
                try:
                    Transport.send(info.get("host"), int(info.get("port")), env)
                    count += 1
                except Exception as e:
                    print(f"Replay failed for {to}: {e}")
                    new_lines.append(line)
        finally:
            path.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
        print(f"Replayed {count} messages from DLQ for {target}")
        return 0

    sp_list = subdlq.add_parser("list", help="List DLQ entries")
    sp_list.add_argument("agent", nargs="?", default="all")
    sp_list.set_defaults(func=cmd_dlq_list)

    sp_rep = subdlq.add_parser("replay", help="Replay DLQ entries for an agent")
    sp_rep.add_argument("agent")
    sp_rep.add_argument("--max", type=int, default=0, help="Max entries to attempt (0=all)")
    sp_rep.set_defaults(func=cmd_dlq_replay)

    sp = sub.add_parser("idp", help="Idempotency store ops")
    subidp = sp.add_subparsers(dest="idp_cmd", required=True)

    def cmd_idp_show(args: argparse.Namespace) -> int:
        path = IDP_DIR / f"{args.agent}.json"
        if not path.exists():
            print("(no idempotency file)")
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"ERROR: {e}")
            return 2
        for k, ts in data.items():
            print(f"{k}\t{ts}")
        return 0

    sp_show = subidp.add_parser("show", help="Show keys for an agent")
    sp_show.add_argument("agent")
    sp_show.set_defaults(func=cmd_idp_show)

    sp = sub.add_parser("task", help="Task operations")
    subtask = sp.add_subparsers(dest="task_cmd", required=True)

    def cmd_task_cancel(args: argparse.Namespace) -> int:
        from dsip.models import MessageType
        from dsip.runtime.agent import Agent, now_iso
        # send a CANCEL using a temporary Agent context
        peers = load_peers()
        self_info = peers.get(args.from_agent) or {
            "agent_id": args.from_agent,
            "host": "127.0.0.1",
            "port": 0,
            "capabilities": [],
        }
        ag = Agent(agent_id=self_info["agent_id"], name="dsipctl", host=self_info["host"], port=int(self_info["port"]), peers=peers, capabilities=self_info.get("capabilities", []))
        ag.send(to_agent_id=args.to_agent, msg_type=MessageType.CANCEL_TASK, payload={"task_id": args.task_id, "reason": args.reason or "operator cancel"}, correlation_id=None, reply_to=args.from_agent)
        print("Cancel sent")
        return 0

    sp_cancel = subtask.add_parser("cancel", help="Send CANCEL_TASK to an agent")
    sp_cancel.add_argument("to_agent")
    sp_cancel.add_argument("task_id")
    sp_cancel.add_argument("--from-agent", default="planner")
    sp_cancel.add_argument("--reason", default="")
    sp_cancel.set_defaults(func=cmd_task_cancel)

    # Leases operations
    sp = sub.add_parser("leases", help="Lease inspection and ops")
    sublease = sp.add_subparsers(dest="lease_cmd", required=True)

    def _iter_leases():
        art = ROOT / "artifacts"
        if not art.exists():
            return
        for task_dir in art.iterdir():
            if not task_dir.is_dir():
                continue
            lp = task_dir / "leases.json"
            if not lp.exists():
                continue
            try:
                data = json.loads(lp.read_text(encoding="utf-8"))
            except Exception:
                continue
            yield (task_dir.name, lp, data)

    def cmd_leases_show(args: argparse.Namespace) -> int:
        now = time.time()
        for task_id, lp, data in _iter_leases() or []:
            for stage, rec in data.items():
                if not rec:
                    continue
                agent = rec.get("agent")
                exp = float(rec.get("expires_at") or 0)
                rem = max(0.0, exp - now)
                print(f"{task_id}\t{stage}\tagent={agent}\texpires_at={exp:.0f}\tremaining={rem:.1f}s")
        return 0

    def cmd_leases_expire(args: argparse.Namespace) -> int:
        # Load lease record for task and stage, send CANCEL
        lp = ROOT / "artifacts" / args.task_id / "leases.json"
        if not lp.exists():
            print("No leases.json for task", args.task_id)
            return 1
        try:
            data = json.loads(lp.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"ERROR: {e}")
            return 2
        rec = (data or {}).get(args.stage)
        if not rec:
            print("No active lease for stage", args.stage)
            return 0
        agent = rec.get("agent")
        if not agent:
            print("Lease has no agent")
            return 1
        from dsip.models import MessageType
        from dsip.runtime.agent import Agent
        peers = load_peers()
        self_info = peers.get(args.from_agent) or {
            "agent_id": args.from_agent,
            "host": "127.0.0.1",
            "port": 0,
            "capabilities": [],
        }
        ag = Agent(agent_id=self_info["agent_id"], name="dsipctl", host=self_info["host"], port=int(self_info["port"]), peers=peers, capabilities=self_info.get("capabilities", []))
        ag.send(to_agent_id=agent, msg_type=MessageType.CANCEL_TASK, payload={"task_id": args.task_id, "reason": args.reason or f"operator expire {args.stage}"}, correlation_id=None, reply_to=args.from_agent)
        print(f"Expire sent to {agent} for task {args.task_id} stage {args.stage}")
        return 0

    def cmd_leases_clean(args: argparse.Namespace) -> int:
        now = time.time()
        pruned = 0
        for task_id, lp, data in _iter_leases() or []:
            changed = False
            if args.expired:
                for k, rec in list(data.items()):
                    if not rec:
                        continue
                    exp = float(rec.get("expires_at") or 0)
                    if exp and exp < now:
                        data[k] = None
                        changed = True
            # Remove file if all entries are None or empty
            if not any(v for v in data.values()):
                try:
                    lp.unlink()
                    pruned += 1
                    continue
                except Exception:
                    pass
            if changed:
                try:
                    lp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
        print(f"Pruned {pruned} lease files")
        return 0

    sp_show = sublease.add_parser("show", help="List active leases")
    sp_show.set_defaults(func=cmd_leases_show)

    sp_exp = sublease.add_parser("expire", help="Send CANCEL for a leased stage")
    sp_exp.add_argument("task_id")
    sp_exp.add_argument("stage", choices=["research", "summarize"])  # current supported
    sp_exp.add_argument("--from-agent", default="planner")
    sp_exp.add_argument("--reason", default="")
    sp_exp.set_defaults(func=cmd_leases_expire)

    sp_clean = sublease.add_parser("clean", help="Prune expired or empty leases")
    sp_clean.add_argument("--expired", action="store_true", help="Null out expired entries before pruning")
    sp_clean.set_defaults(func=cmd_leases_clean)

    def cmd_leases_wait(args: argparse.Namespace) -> int:
        import time as _t
        deadline = _t.time() + float(args.timeout)
        lp = ROOT / "artifacts" / args.task_id / "leases.json"
        while True:
            if not lp.exists():
                print("no leases file; done")
                return 0
            try:
                data = json.loads(lp.read_text(encoding="utf-8")) or {}
            except Exception:
                data = {}
            rec = data.get(args.stage) if args.stage else None
            if args.stage:
                if not rec:
                    print("stage cleared")
                    return 0
            else:
                if not any(v for v in data.values()):
                    print("all stages cleared")
                    return 0
            if _t.time() >= deadline:
                print("timeout waiting for lease")
                return 2
            _t.sleep(1.0)

    sp_wait = sublease.add_parser("wait", help="Wait until lease cleared for a task")
    sp_wait.add_argument("task_id")
    sp_wait.add_argument("--stage", choices=["research", "summarize"], default=None)
    sp_wait.add_argument("--timeout", type=float, default=120.0)
    sp_wait.set_defaults(func=cmd_leases_wait)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
