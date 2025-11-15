# Dynamic Swarm Intelligence Protocol (DSIP)

DSIP is a decentralized protocol for autonomous AI agents to discover tasks, bid, collaborate, verify, and deliver results without a central orchestrator.

- Protocol spec: docs/DSIP_v0.md
- JSON Schemas: schemas/
- Python models: dsip/

## Quickstart

Prereqs: Python 3.10+

1) Install deps (none external beyond stdlib for core; set env for TLS as needed)

2) Start all agents locally:

```
python tools/harness.py --all
```

Or run separately in different terminals:

```
python -m agents.planner_llm
python -m agents.worker1_research
python -m agents.worker2_summarizer
python -m agents.critic
```

3) Inspect runtime:

```
python tools/dsipctl.py peers
python tools/dsipctl.py metrics scrape planner
python tools/dsipctl.py leases show
python tools/dsipctl.py rep show all
```

## Configuration

- Security
  - DSIP_SEC_STRICT=1 to enforce HMAC verify
  - DSIP_TLS=1, DSIP_TLS_CERT, DSIP_TLS_KEY; optional DSIP_TLS_REQUIRE_CLIENT=1, DSIP_TLS_CA
- Reliability
  - DSIP_RETRY_INTERVAL, DSIP_RETRY_MAX, DSIP_RETRY_JITTER, DSIP_RETRY_BACKOFF_MAX
  - DSIP_IDP_TTL
- Discovery
  - DSIP_DISCOVERY=1, DSIP_TOPIC
  - DSIP_STALE_SEC, DSIP_HEARTBEAT_INTERVAL
- Tasking
  - DSIP_LEASE_TTL, DSIP_REP_WEIGHT, DSIP_CAP_WEIGHT, DSIP_VERIFY_QUORUM
- Reputation
  - DSIP_REP_HALFLIFE, DSIP_REP_NORM
- Observability
  - DSIP_METRICS_PORT (default port+1000)
- Artifacts
  - DSIP_ART_TTL_DAYS

## CLI

```
python tools/dsipctl.py peers
python tools/dsipctl.py rep show all [--capability research|summarize|verify]
python tools/dsipctl.py rep bump <agent> <key> <amount> [--capability ...]
python tools/dsipctl.py cas gc [--ttl-days N]
python tools/dsipctl.py metrics scrape [agent|all]
python tools/dsipctl.py dlq list [agent|all]
python tools/dsipctl.py dlq replay <agent> [--max N]
python tools/dsipctl.py idp show <agent>
python tools/dsipctl.py task cancel <to_agent> <task_id> [--from-agent planner] [--reason txt]
python tools/dsipctl.py leases show | expire <task_id> <stage> | clean [--expired] | wait <task_id> [--stage ...]
```

## Testing

- Smoke test:

```
python tools/smoke.py
```

- Quorum verification: add critic2/critic3 with capability "verify" in peers.json and start them (copy critic agent or reuse critic in separate terminals) to exercise majority voting.

