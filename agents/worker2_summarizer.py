import json
from pathlib import Path
import threading
import time
import os
import random

from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso
from dsip.integrations import LLM
from dsip.reputation import bump
from dsip.artifacts import write_text, update_manifest

PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"
ROOT = Path(__file__).resolve().parents[1]


def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {v["agent_id"]: v for v in raw.values()}


def summarize_text(text: str) -> str:
    llm = LLM()
    if not llm.available():
        # simple heuristic summarizer fallback
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        sample = lines[:8]
        return " ".join(sample)[:900]
    content = llm.chat(
        "You are a precise summarizer.",
        f"Summarize the following into ~150-200 words, crisp bullet-like sentences without markdown.\n\n{text}",
    )
    return content.strip()


def main():
    peers = load_peers()
    self_info = peers["worker2"]
    agent = Agent(agent_id=self_info["agent_id"], name="Worker2Summarizer", host=self_info["host"], port=self_info["port"], peers=peers, capabilities=self_info.get("capabilities", []))
    busy = {"working": False}

    def on_task_broadcast(env):
        payload = env.payload
        reqs = payload.get("requirements", [])
        if "summarize" in reqs:
            # dynamic capacity
            if busy["working"]:
                capacity = 0.3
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
                    "confidence": 0.85 if not busy["working"] else 0.6,
                    "capacity": capacity,
                    "rationale": "I can summarize"
                },
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )

    def on_context_share(env):
        ctx = env.payload.get("context", {})
        if ctx.get("step") != "summarize":
            return
        findings = ctx.get("findings", [])
        task_id = env.payload.get("task_id") or ctx.get("task_id") or ""
        delay_ms = int(os.getenv("DSIP_WORKER_DELAY_MS", "0"))
        fail_pct = float(os.getenv("DSIP_WORKER_FAIL_PCT", "0.0"))
        # Accept lease
        agent.send(
            to_agent_id=env.from_,
            msg_type=MessageType.LEASE_ACCEPTED,
            payload={"task_id": task_id, "stage": "summarize", "assignee": agent.agent_id},
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )
        if agent.is_cancelled(task_id):
            return
        busy["working"] = True
        stop_flag = {"stop": False}
        def renew_loop():
            while not stop_flag["stop"]:
                try:
                    agent.send(to_agent_id=env.from_, msg_type=MessageType.LEASE_RENEW, payload={"task_id": task_id, "stage": "summarize", "assignee": agent.agent_id})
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
        # Optional failure: skip submit
        if fail_pct > 0 and random.random() < fail_pct:
            print(f"[WORKER2_SUMMARIZER] Simulated failure for task {task_id}")
            stop_flag["stop"] = True
            busy["working"] = False
            return
        text = "\n".join(str(x) for x in findings)
        summary = summarize_text(text)
        artifact_path = write_text(task_id, "summary.txt", summary + "\n")
        manifest_path = update_manifest(task_id, [artifact_path])
        artifacts = [artifact_path, manifest_path]
        print(f"[WORKER2_SUMMARIZER] Wrote {artifact_path} at {now_iso()}")
        bump(agent.agent_id, "submits", 1)
        agent.send(
            to_agent_id=env.from_,
            msg_type=MessageType.WORK_SUBMIT,
            payload={
                "task_id": task_id or env.payload.get("task_id"),
                "stage": "summarize",
                "result": {"ok": True, "summary": summary},
                "artifacts": artifacts,
            },
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )
        stop_flag["stop"] = True
        busy["working"] = False

    agent.on(MessageType.TASK_BROADCAST, on_task_broadcast)
    agent.on(MessageType.CONTEXT_SHARE, on_context_share)

    agent.run_forever()


if __name__ == "__main__":
    main()
