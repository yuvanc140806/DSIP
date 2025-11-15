import threading
import time
import urllib.request
import urllib.error
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PEERS = json.loads((ROOT / "peers.json").read_text(encoding="utf-8"))


def _start(target, name):
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t


def main():
    # Start agents
    from agents.planner_llm import main as planner_main
    from agents.worker1_research import main as w1_main
    from agents.worker2_summarizer import main as w2_main
    from agents.critic import main as critic_main

    _start(planner_main, "planner")
    _start(w1_main, "worker1")
    _start(w2_main, "worker2")
    _start(critic_main, "critic")

    # Allow startup
    time.sleep(2.0)

    # Scrape planner metrics a few times
    planner = PEERS["planner"]
    url = f"http://{planner['host']}:{int(planner['port']) + 1000}/metrics"
    for i in range(5):
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            print("=== metrics attempt", i + 1)
            print(body.strip().splitlines()[:10])
        except (urllib.error.URLError, TimeoutError) as e:
            print("metrics error:", e)
        time.sleep(1.0)

    # Let agents run a short while
    print("Smoke test running for 10s...")
    time.sleep(10.0)
    print("Done. Check artifacts/, logs/, and use tools/dsipctl.py for inspection.")


if __name__ == "__main__":
    main()
