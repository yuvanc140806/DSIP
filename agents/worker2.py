import json
from pathlib import Path

from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso

PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"
ROOT = Path(__file__).resolve().parents[1]


def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {v["agent_id"]: v for v in raw.values()}


def main():
    peers = load_peers()
    self_info = peers["worker2"]
    agent = Agent(agent_id=self_info["agent_id"], name="Worker2", host=self_info["host"], port=self_info["port"], peers=peers, capabilities=self_info.get("capabilities", []))

    def on_task_broadcast(env):
        payload = env.payload
        reqs = payload.get("requirements", [])
        if "execute_step2" in reqs:
            agent.send(
                to_agent_id=env._from,
                msg_type=MessageType.TASK_BID,
                payload={
                    "task_id": payload["task_id"],
                    "bidder_id": agent.agent_id,
                    "confidence": 0.85,
                    "rationale": "I can perform step 2"
                },
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )

    def on_context_share(env):
        ctx = env.payload.get("context", {})
        if ctx.get("step") != "step2":
            return
        inputs = ctx.get("input_artifacts", [])
        # Optionally read previous output
        prev_content = ""
        if inputs:
            try:
                prev_content = Path(inputs[0]).read_text(encoding="utf-8")
            except Exception:
                prev_content = ""
        out_file = ROOT / "output_step2.txt"
        out_file.write_text((prev_content or "") + "WORK_2\n", encoding="utf-8")
        artifacts = [str(out_file)]
        print(f"[WORKER2] Wrote {out_file} at {now_iso()}")
        agent.send(
            to_agent_id=env._from,
            msg_type=MessageType.WORK_SUBMIT,
            payload={
                "task_id": env.payload.get("task_id"),
                "stage": "step2",
                "result": {"ok": True},
                "artifacts": artifacts,
            },
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )

    agent.on(MessageType.TASK_BROADCAST, on_task_broadcast)
    agent.on(MessageType.CONTEXT_SHARE, on_context_share)

    agent.run_forever()


if __name__ == "__main__":
    main()
