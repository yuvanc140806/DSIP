import threading
import time
import argparse


def _start(target, name):
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t


def main():
    parser = argparse.ArgumentParser(description="DSIP local test harness")
    parser.add_argument("--planner", action="store_true", help="Start planner")
    parser.add_argument("--worker1", action="store_true", help="Start worker1")
    parser.add_argument("--worker2", action="store_true", help="Start worker2")
    parser.add_argument("--critic", action="store_true", help="Start critic")
    parser.add_argument("--all", action="store_true", help="Start all agents")
    args = parser.parse_args()

    want_all = args.all or not any([args.planner, args.worker1, args.worker2, args.critic])

    threads = []
    if want_all or args.planner:
        from agents.planner_llm import main as planner_main
        threads.append(_start(planner_main, "planner"))
    if want_all or args.worker1:
        from agents.worker1_research import main as worker1_main
        threads.append(_start(worker1_main, "worker1"))
    if want_all or args.worker2:
        from agents.worker2_summarizer import main as worker2_main
        threads.append(_start(worker2_main, "worker2"))
    if want_all or args.critic:
        from agents.critic import main as critic_main
        threads.append(_start(critic_main, "critic"))

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
