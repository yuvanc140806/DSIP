import argparse
import json
import os
import time

from dsip.discovery.zeroconf import Discovery
from dsip.reputation import _load as load_rep  # internal use


def cmd_reputation(args):
    db = load_rep()
    print(json.dumps(db, indent=2, ensure_ascii=False))


def cmd_discovery(args):
    topic = os.getenv("DSIP_TOPIC", "").strip()
    # Use a transient discovery with a dummy agent_id and port 0
    disc = Discovery(agent_id=f"cli_{int(time.time())}", port=0, capabilities=[], topic=topic)
    disc.start()
    try:
        time.sleep(args.wait)
        peers = disc.get_peers()
        print(json.dumps(peers, indent=2, ensure_ascii=False))
    finally:
        disc.stop()


def main():
    p = argparse.ArgumentParser(description="DSIP Inspect CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    s1 = sub.add_parser("reputation", help="Show local reputation database")
    s1.set_defaults(func=cmd_reputation)

    s2 = sub.add_parser("discovery", help="List discovered peers (optionally filtered by DSIP_TOPIC)")
    s2.add_argument("--wait", type=float, default=1.5, help="Seconds to wait for discovery")
    s2.set_defaults(func=cmd_discovery)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
