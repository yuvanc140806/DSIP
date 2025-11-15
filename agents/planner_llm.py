import json
import threading
import time
import uuid
from pathlib import Path
import os

from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso
from dsip.integrations import LLM
from dsip.reputation import score as rep_score
from dsip.reputation import bump as rep_bump
from dsip.artifacts import task_dir

PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"


def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {v["agent_id"]: v for v in raw.values()}


def main():
    peers = load_peers()
    self_info = peers["planner"]
    agent = Agent(agent_id=self_info["agent_id"], name="PlannerLLM", host=self_info["host"], port=self_info["port"], peers=peers, capabilities=self_info.get("capabilities", []))
    llm = LLM()

    goal = "Research top 5 emerging cybersecurity threats for 2026 and produce a concise summary."
    steps = llm.plan(goal)
    if not steps:
        steps = ["research", "summarize"]

    task_id = str(uuid.uuid4())
    rep_weight = float(os.getenv("DSIP_REP_WEIGHT", "0.5"))
    cap_weight = float(os.getenv("DSIP_CAP_WEIGHT", "0.3"))
    lease_ttl = int(os.getenv("DSIP_LEASE_TTL", "60"))

    # Track bids by step (dynamic)
    bids: dict[str, dict] = {}
    selection_done: dict[str, bool] = {}
    current_step_index = 0
    state_lock = threading.Lock()
    # dynamic results per step
    results_by_step: dict[str, dict] = {}
    # lease timers per stage (dynamic)
    lease_timer: dict[str, threading.Timer | None] = {}
    leases: dict[str, dict | None] = {}

    def _leases_path():
        return task_dir(task_id) / "leases.json"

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

    def _write_leases():
        try:
            p = _leases_path()
            payload = {k: v for k, v in leases.items() if v}
            _atomic_write(p, json.dumps(payload, ensure_ascii=False, indent=2))
        except Exception:
            pass
    # critics and quorum
    critics = [info["agent_id"] for info in peers.values() if "capabilities" in info and any(c == "verify" for c in info["capabilities"])]
    if not critics:
        critics = ["critic"]
    q_env = os.getenv("DSIP_VERIFY_QUORUM", "auto")
    if q_env == "auto":
        quorum = max(1, (len(critics) // 2) + 1)
    else:
        try:
            quorum = max(1, int(q_env))
        except Exception:
            quorum = 1
    verify_votes = []
    verify_done = False

    def _select_and_assign(step: str):
        with state_lock:
            if selection_done.get(step):
                return
            selection_done[step] = True
            entries = dict(bids.get(step, {}))
        if not entries:
            return
        # choose highest combined score
        best_agent = None
        best_val = -1.0
        for aid, rec in entries.items():
            val = (
                float(rec.get("confidence", 0.0))
                + rep_weight * float(rec.get("rep", 0.0))
                + cap_weight * float(rec.get("capacity", 1.0))
            )
            if val > best_val:
                best_val = val
                best_agent = aid
        if not best_agent:
            return
        # Build context dynamically
        ctx = {"step": step, "instruction": f"Execute step: {step}"}
        if step == "research":
            ctx.update({"query": goal})
        elif step == "summarize":
            # pass forward any findings if present
            prev = results_by_step.get("research", {})
            findings = prev.get("findings") or prev
            ctx.update({"goal": goal, "findings": findings})
        else:
            ctx.update({"goal": goal, "prev_results": results_by_step})
        agent.send(
            to_agent_id=best_agent,
            msg_type=MessageType.CONTEXT_SHARE,
            payload={
                "task_id": task_id,
                "context": ctx,
            },
            correlation_id=None,
            reply_to=agent.agent_id,
        )
        # start lease timer for this step
        def _on_timeout_for(a_step=step, a_to=best_agent):
            try:
                agent.send(to_agent_id=a_to, msg_type=MessageType.CANCEL_TASK, payload={"task_id": task_id, "reason": "lease expired"})
                try:
                    rep_bump(a_to, "lease_expired", 1, capability=a_step)
                except Exception:
                    pass
            except Exception:
                pass
        with state_lock:
            leases[step] = {"agent": best_agent, "expires_at": time.time() + lease_ttl}
            _write_leases()
            t = threading.Timer(lease_ttl, _on_timeout_for)
            lease_timer[step] = t
        t.start()

    def on_task_bid(env):
        payload = env.payload
        bidder = payload.get("bidder_id")
        conf = float(payload.get("confidence", 0.0))
        capacity = float(payload.get("capacity", 1.0))
        # current active step
        try:
            step = steps[current_step_index]
        except Exception:
            return
        with state_lock:
            bids.setdefault(step, {})[bidder] = {"confidence": conf, "rep": rep_score(bidder, capability=step), "capacity": capacity}
        try:
            rep_bump(bidder, "bids", 1, capability=step)
        except Exception:
            pass
        # small debounce window before selection
        if not selection_done.get(step):
            threading.Timer(0.8, _select_and_assign, args=(step,)).start()

    def on_work_submit(env):
        nonlocal current_step_index, verify_votes, verify_done
        payload = env.payload
        stage = payload.get("stage")
        # Verify messages handled in the next branch
        if stage != "verify":
            # Only process if this matches current active step
            try:
                step = steps[current_step_index]
            except Exception:
                return
            if stage != step:
                return
            # cancel lease timer and clear lease
            with state_lock:
                try:
                    t = lease_timer.get(step)
                    if t:
                        t.cancel()
                        lease_timer[step] = None
                except Exception:
                    pass
                leases[step] = None
                _write_leases()
            # progress update
            agent.send(
                to_agent_id=None,
                msg_type=MessageType.TASK_UPDATE,
                payload={"task_id": task_id, "stage": f"{step}_done", "message": f"Step {step} completed"},
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )
            # store step result
            result = payload.get("result", {})
            with state_lock:
                results_by_step[step] = result
            try:
                rep_bump(env.from_, "submits", 1, capability=step)
            except Exception:
                pass
            # advance to next step or verify
            with state_lock:
                current_step_index += 1
                idx = current_step_index
            if idx < len(steps):
                next_step = steps[idx]
                with state_lock:
                    selection_done[next_step] = False
                    bids[next_step] = {}
                agent.send(
                    to_agent_id=None,
                    msg_type=MessageType.TASK_BROADCAST,
                    payload={
                        "task_id": task_id,
                        "goal": goal,
                        "requirements": [next_step],
                    },
                    correlation_id=None,
                    reply_to=agent.agent_id,
                )
            else:
                # completed all steps -> request verification
                agent.send(
                    to_agent_id=None,
                    msg_type=MessageType.TASK_UPDATE,
                    payload={"task_id": task_id, "stage": "all_steps_done", "message": "All steps done, requesting verification"},
                    correlation_id=env.msg_id,
                    reply_to=agent.agent_id,
                )
                verify_votes = []
                verify_done = False
                for c in critics:
                    agent.send(
                        to_agent_id=c,
                        msg_type=MessageType.VERIFY_REQUEST,
                        payload={
                            "task_id": task_id,
                            "criteria": ["non-empty", "length>=100"],
                            "target_msg_id": env.msg_id,
                            "goal": goal,
                        },
                        correlation_id=env.msg_id,
                        reply_to=agent.agent_id,
                    )
        elif stage == "verify":
            if verify_done:
                return
            ok = bool(payload.get("result", {}).get("ok"))
            verify_votes.append(ok)
            yes = sum(1 for v in verify_votes if v)
            no = sum(1 for v in verify_votes if not v)
            enough = yes >= quorum or no >= quorum or len(verify_votes) >= len(critics)
            if not enough:
                return
            final_ok = yes >= quorum and yes >= no
            verify_done = True
            note = payload.get("result", {}).get("note")
            agent.send(
                to_agent_id=None,
                msg_type=MessageType.TASK_UPDATE,
                payload={"task_id": task_id, "stage": "verified", "message": f"Verification ok={final_ok}: yes={yes} no={no} quorum={quorum}; {note}"},
                correlation_id=env.msg_id,
                reply_to=agent.agent_id,
            )
            print(f"[PLANNER_LLM] Task {task_id} completed at {now_iso()} with verified={final_ok}")

    def on_lease(env):
        # reset timer on lease acceptance (renewal)
        try:
            stg = env.payload.get("stage")
        except Exception:
            stg = None
        if stg in lease_timer and lease_timer[stg] is not None:
            try:
                with state_lock:
                    lease_timer[stg].cancel()
            except Exception:
                pass
            # restart timer
            def _timeout_for(a_stage=stg, a_to=env.from_):
                try:
                    agent.send(to_agent_id=a_to, msg_type=MessageType.CANCEL_TASK, payload={"task_id": task_id, "reason": "lease expired"})
                    try:
                        rep_bump(a_to, "lease_expired", 1, capability=a_stage)
                    except Exception:
                        pass
                except Exception:
                    pass
            t = threading.Timer(lease_ttl, _timeout_for)
            with state_lock:
                lease_timer[stg] = t
            t.start()
            # extend lease and persist
            with state_lock:
                leases[stg] = {"agent": env.from_, "expires_at": time.time() + lease_ttl}
                _write_leases()

    agent.on(MessageType.TASK_BID, on_task_bid)
    agent.on(MessageType.LEASE_ACCEPTED, on_lease)
    agent.on(MessageType.LEASE_RENEW, on_lease)
    agent.on(MessageType.WORK_SUBMIT, on_work_submit)

    agent.start()

    def kickoff():
        time.sleep(0.5)
        # announce start and broadcast the first planned step
        print(f"[PLANNER_LLM] Broadcasting step '{steps[0]}' for task {task_id}")
        agent.send(to_agent_id=None, msg_type=MessageType.TASK_UPDATE, payload={"task_id": task_id, "stage": "start", "message": f"Planning steps: {steps}"}, correlation_id=None, reply_to=agent.agent_id)
        first = steps[0]
        with state_lock:
            bids[first] = {}
            selection_done[first] = False
        agent.send(to_agent_id=None, msg_type=MessageType.TASK_BROADCAST, payload={"task_id": task_id, "goal": goal, "requirements": [first]}, correlation_id=None, reply_to=agent.agent_id)

    threading.Thread(target=kickoff, daemon=True).start()

    def lease_metrics_loop():
        while True:
            try:
                now = time.time()
                for stg in ("research", "summarize"):
                    rec = leases.get(stg)
                    if rec and isinstance(rec, dict):
                        rem = max(0.0, float(rec.get("expires_at", 0.0)) - now)
                    else:
                        rem = 0.0
                    # Use distinct keys to expose per-stage remaining seconds
                    agent._metrics[f"lease_{stg}_remaining"] = float(rem)
            except Exception:
                pass
            time.sleep(1.0)

    threading.Thread(target=lease_metrics_loop, daemon=True).start()

    agent.run_forever()


if __name__ == "__main__":
    main()
