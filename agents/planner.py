import json
import threading
import time
import uuid
from pathlib import Path
from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso
PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"
def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    # map: agent_id -> info
    return {v["agent_id"]: v for v in raw.values()}
def main():
    peers = load_peers()
    self_info = peers["planner"]
    agent = Agent(agent_id=self_info["agent_id"], name="Planner", host=self_info["host"], port=self_info["port"], peers=peers, capabilities=self_info.get("capabilities", []))
    task_id = str(uuid.uuid4())
    def on_task_bid(env):
        payload = env.payload
        bidder = payload.get("bidder_id")
        # Route step1 to worker1, step2 to worker2
        if bidder == "worker1":
            agent.send(
                to_agent_id="worker1",
                msg_type=MessageType.CONTEXT_SHARE,
                payload={
                    "task_id": task_id,
                    "context": {
                        "step": "step1",
                        "instruction": "Write WORK_1 to output_step1.txt"
                    }
                },
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )
    def on_work_submit(env):
        payload = env.payload
        stage = payload.get("stage")
        if stage == "step1":
            # forward context to worker2
            artifacts = payload.get("artifacts", [])
            agent.send(
                to_agent_id="worker2",
                msg_type=MessageType.CONTEXT_SHARE,
                payload={
                    "task_id": task_id,
                    "context": {
                        "step": "step2",
                        "instruction": "Read previous artifact and write WORK_2 to output_step2.txt",
                        "input_artifacts": artifacts
                    }
                },
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )
        elif stage == "step2":
            print(f"[PLANNER] Task {task_id} completed at {now_iso()} with artifacts={payload.get('artifacts', [])}")
    agent.on(MessageType.TASK_BID, on_task_bid)
    agent.on(MessageType.WORK_SUBMIT, on_work_submit)
    agent.start()
    def kickoff():
        time.sleep(0.5)
        print(f"[PLANNER] Broadcasting task {task_id}")
        agent.send(
            to_agent_id=None,
            msg_type=MessageType.TASK_BROADCAST,
            payload={
                "task_id": task_id,
                "goal": "Two-step demo: step1 then step2",
                "requirements": ["execute_step1", "execute_step2"],
            },
        )

    threading.Thread(target=kickoff, daemon=True).start()

    agent.run_forever()


if __name__ == "__main__":
    main()
