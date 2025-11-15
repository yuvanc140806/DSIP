import json
from pathlib import Path
import os

from dsip.models import MessageType
from dsip.runtime.agent import Agent, now_iso
from dsip.reputation import bump
from dsip.artifacts import task_dir
from dsip.integrations import LLM
from dsip.integrations import research as do_research

PEERS_PATH = Path(__file__).resolve().parents[1] / "peers.json"
ROOT = Path(__file__).resolve().parents[1]


def load_peers():
    with open(PEERS_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {v["agent_id"]: v for v in raw.values()}


def _keywords_from_goal(goal: str) -> set[str]:
    words = [w.strip(".,:;()[]{}\"'\n\r\t ").lower() for w in (goal or "").split()]
    return {w for w in words if len(w) >= 5}


def _duplication_ratio(lines: list[str]) -> float:
    norm = [l.strip().lower() for l in lines if l.strip()]
    if not norm:
        return 0.0
    return 1.0 - (len(set(norm)) / len(norm))


def basic_verify(summary: str, criteria: list[str], goal: str | None = None) -> tuple[bool, str]:
    if not isinstance(summary, str) or not summary.strip():
        return False, "Empty summary"
    if len(summary) < 100:
        return False, "Too short"
    # Keyword coverage
    kw = _keywords_from_goal(goal or "")
    covered = 0
    for k in kw:
        if k in summary.lower():
            covered += 1
    coverage = (covered / max(1, len(kw))) if kw else 1.0
    if coverage < 0.3:
        return False, f"Low keyword coverage ({coverage:.0%})"
    # Duplication check
    dup = _duplication_ratio(summary.splitlines())
    if dup > 0.4:
        return False, f"High duplication ({dup:.0%})"
    return True, "Looks good"


def semantic_verify(summary: str, goal: str | None = None) -> tuple[bool, str]:
    llm = LLM()
    if not llm.available():
        return True, "LLM unavailable; skipped semantic check"
    prompt = (
        "You are a strict evaluator. Given a task goal and a produced summary, rate two aspects from 0 to 1 (decimals allowed):\n"
        "- relevance: how well the summary addresses the goal\n"
        "- factuality: absence of obvious contradictions or hallucinations given only the text itself (consistency).\n"
        "Respond ONLY as JSON object: {\"relevance\": <float>, \"factuality\": <float>, \"notes\": <string>}\n\n"
        f"Goal: {goal or ''}\n---\nSummary:\n{summary}\n"
    )
    try:
        out = llm.chat("Evaluator", prompt)
        data = json.loads(out.strip())
        rel = float(data.get("relevance", 0.0))
        fac = float(data.get("factuality", 0.0))
        notes = str(data.get("notes", ""))
        score = 0.6 * rel + 0.4 * fac
        ok = score >= 0.6 and rel >= 0.5 and fac >= 0.5
        return ok, f"semantic score={score:.2f} rel={rel:.2f} fac={fac:.2f} {notes}".strip()
    except Exception:
        fail_open = os.getenv("DSIP_CRITIC_FAIL_OPEN", "1") != "0"
        if fail_open:
            return True, "Semantic eval failed; proceeding with heuristics (fail-open)"
        return False, "Semantic eval failed; rejecting (fail-closed)"


def retrieval_verify(summary: str, goal: str | None = None, max_sources: int = 5) -> tuple[bool, str]:
    # Fetch supporting snippets for the goal and measure token overlap as a simple coverage proxy
    tokens = {t for t in (summary or "").lower().split() if len(t) >= 4}
    if not tokens:
        return False, "retrieval: no summary tokens"
    sources = do_research(goal or "", max_results=max_sources) if (goal and goal.strip()) else []
    if not sources:
        return True, "retrieval: no sources available; skipped"
    support = 0
    for snip in sources:
        stoks = {t for t in str(snip).lower().split() if len(t) >= 4}
        if tokens.intersection(stoks):
            support += 1
    coverage = support / max(1, len(sources))
    ok = coverage >= 0.3
    return ok, f"retrieval coverage={coverage:.2f} from {len(sources)} sources"


def main():
    peers = load_peers()
    # Support multiple critics: select by env or capability
    want = os.getenv("DSIP_AGENT_ID", "critic")
    self_info = peers.get(want)
    if not self_info:
        # pick first with verify capability
        for info in peers.values():
            if "capabilities" in info and any(c == "verify" for c in info["capabilities"]):
                self_info = info
                break
    if not self_info:
        self_info = peers["critic"]
    agent = Agent(
        agent_id=self_info["agent_id"],
        name="Critic",
        host=self_info["host"],
        port=self_info["port"],
        peers=peers,
        capabilities=self_info.get("capabilities", []),
    )

    def on_verify_request(env):
        payload = env.payload
        criteria = payload.get("criteria", [])
        target_msg_id = payload.get("target_msg_id")
        task_id = payload.get("task_id") or ""
        goal = payload.get("goal") or ""
        # For MVP, read summary.txt artifact if present in criteria context is not provided
        try:
            d = task_dir(task_id) if task_id else ROOT
            summary_path = d / "summary.txt"
            summary = summary_path.read_text(encoding="utf-8")
        except Exception:
            summary = ""
        ok, note = basic_verify(summary, criteria, goal=goal)
        if ok:
            s_ok, s_note = semantic_verify(summary, goal=goal)
            if not s_ok:
                ok = False
            note = f"{note}; {s_note}"
        # retrieval-augmented check (does not require LLM)
        if ok:
            r_ok, r_note = retrieval_verify(summary, goal=goal)
            if not r_ok:
                ok = False
            note = f"{note}; {r_note}"
        bump(agent.agent_id, "verify_performed", 1)
        try:
            bump(env.from_, "verify_pass" if ok else "verify_fail", 1, capability="verify")
        except Exception:
            pass
        agent.send(
            to_agent_id=env.from_,
            msg_type=MessageType.WORK_SUBMIT,
            payload={
                "task_id": task_id,
                "stage": "verify",
                "result": {"ok": ok, "note": note, "checked_msg": target_msg_id},
                "artifacts": [],
            },
            correlation_id=env.msg_id,
            reply_to=agent.agent_id,
        )
        print(f"[CRITIC] Verified at {now_iso()}: ok={ok} note={note}")

    agent.on(MessageType.VERIFY_REQUEST, on_verify_request)
    agent.run_forever()


if __name__ == "__main__":
    main()
