import json
from pathlib import Path
import threading
import time
import os
import random

from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso
from dsip.integrations import research as do_research
from dsip.reputation import bump
from dsip.artifacts import write_json, update_manifest

PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"
ROOT = Path(__file__).resolve().parents[1]


def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {v["agent_id"]: v for v in raw.values()}


def main():
    peers = load_peers()
    self_info = peers["worker1"]
    agent = Agent(agent_id=self_info["agent_id"], name="Worker1Research", host=self_info["host"], port=self_info["port"], peers=peers, capabilities=self_info.get("capabilities", []))
    busy = {"working": False}

    def on_task_broadcast(env):
        payload = env.payload
        reqs = payload.get("requirements", [])
        if "research" in reqs:
            # dynamic capacity: if busy, reduce capacity and possibly skip
            if busy["working"]:
                capacity = 0.2
                # optional pause threshold
                if capacity < 0.25:
                    return
            else:
                capacity = 1.0
            bump(agent.agent_id, "bids", 1)
            agent.send(
                to_agent_id=env.from_,
                msg_type=MessageType.TASK_BID,
                payload={
                    "task_id": payload["task_id"],
                    "bidder_id": agent.agent_id,
                    "confidence": 0.9 if not busy["working"] else 0.6,
                    "capacity": capacity,
                    "rationale": "I can research"
                },
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )

    def on_cancel(env):
        # No action needed; runtime records cancellation. This logs awareness.
        payload = env.payload
        print(f"[WORKER1_RESEARCH] Cancel received for task {payload.get('task_id')} at {now_iso()}")

    def on_context_share(env):
        ctx = env.payload.get("context", {})
        if ctx.get("step") != "research":
            return
        query = ctx.get("query") or ctx.get("goal") or ""
        task_id = env.payload.get("task_id") or ctx.get("task_id") or ""
        delay_ms = int(os.getenv("DSIP_WORKER_DELAY_MS", "0"))
        fail_pct = float(os.getenv("DSIP_WORKER_FAIL_PCT", "0.0"))
        # Send lease acceptance
        agent.send(
            to_agent_id=env.from_,
            msg_type=MessageType.LEASE_ACCEPTED,
            payload={"task_id": task_id, "stage": "research", "assignee": agent.agent_id},
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )
        # Respect cancellation before starting
        if agent.is_cancelled(task_id):
            return
        # Mark busy and start lease renewal heartbeat
        busy["working"] = True
        stop_flag = {"stop": False}
        def renew_loop():
            while not stop_flag["stop"]:
                try:
                    agent.send(to_agent_id=env.from_, msg_type=MessageType.LEASE_RENEW, payload={"task_id": task_id, "stage": "research", "assignee": agent.agent_id})
                except Exception:
                    pass
                for _ in range(0, 10):
                    if stop_flag["stop"]:
                        break
                    time.sleep(1)
        threading.Thread(target=renew_loop, daemon=True).start()
        # Optional delay
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
        # Optional failure: skip submit to force lease expiry
        if fail_pct > 0 and random.random() < fail_pct:
            print(f"[WORKER1_RESEARCH] Simulated failure for task {task_id}")
            stop_flag["stop"] = True
            busy["working"] = False
            return
        findings = do_research(query, max_results=8)
        artifact_path = write_json(task_id, "research_findings.json", {"query": query, "findings": findings})
        manifest_path = update_manifest(task_id, [artifact_path])
        artifacts = [artifact_path, manifest_path]
        print(f"[WORKER1_RESEARCH] Wrote {artifact_path} at {now_iso()}")
        bump(agent.agent_id, "submits", 1)
        agent.send(
            to_agent_id=env.from_,
            msg_type=MessageType.WORK_SUBMIT,
            payload={
                "task_id": task_id or env.payload.get("task_id"),
                "stage": "research",
                "result": {"ok": True, "findings": findings},
                "artifacts": artifacts,
            },
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )
        # Stop renewals and clear busy
        stop_flag["stop"] = True
        busy["working"] = False

    agent.on(MessageType.TASK_BROADCAST, on_task_broadcast)
    agent.on(MessageType.CONTEXT_SHARE, on_context_share)
    agent.on(MessageType.CANCEL_TASK, on_cancel)

    agent.run_forever()


if __name__ == "__main__":
    main()
