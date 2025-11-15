# DSIP Execution Runbook

This guide shows how to run the DSIP swarm, inspect it, and exercise optional features on Windows.

## Prerequisites
- Python 3.10+
- Terminal/PowerShell

## Start everything (quickest)
- Command:
  - `python tools/harness.py --all`
- What it does:
  - Starts planner, worker1 (research), worker2 (summarizer), and critic in one process.
- Inspect right away:
  - `python tools/dsipctl.py peers`
  - `python tools/dsipctl.py metrics scrape planner`
  - `python tools/dsipctl.py leases show`
  - `python tools/dsipctl.py rep show all`

## Start agents individually (separate terminals)
1) Planner
   - `python -m agents.planner_llm`
2) Worker1 (research)
   - `python -m agents.worker1_research`
3) Worker2 (summarizer)
   - `python -m agents.worker2_summarizer`
4) Critic
   - `python -m agents.critic`

## Optional: multi-critic quorum
1) Edit `peers.json` and add entries, for example:
```
  "critic2": {"agent_id": "critic2", "host": "127.0.0.1", "port": 9105, "capabilities": ["verify"]},
  "critic3": {"agent_id": "critic3", "host": "127.0.0.1", "port": 9106, "capabilities": ["verify"]}
```
2) Start multiple critics (new terminals):
- `set DSIP_AGENT_ID=critic & python -m agents.critic`
- `set DSIP_AGENT_ID=critic2 & python -m agents.critic`
- `set DSIP_AGENT_ID=critic3 & python -m agents.critic`
3) (Optional) Set planner quorum:
- In the planner terminal: `set DSIP_VERIFY_QUORUM=2` then `python -m agents.planner_llm`

## Optional: worker flakiness (to test retries/DLQ/leases)
- Add delay and failure probability to workers:
  - Worker1: `set DSIP_WORKER_DELAY_MS=3000 & set DSIP_WORKER_FAIL_PCT=0.3 & python -m agents.worker1_research`
  - Worker2: `set DSIP_WORKER_DELAY_MS=1500 & set DSIP_WORKER_FAIL_PCT=0.2 & python -m agents.worker2_summarizer`
- Inspect DLQ/leases/reputation:
  - `python tools/dsipctl.py dlq list planner`
  - `python tools/dsipctl.py leases show`
  - `python tools/dsipctl.py rep show all`

## Security options (optional)
- Enforce HMAC verification on receivers:
  - `set DSIP_SEC_STRICT=1`
- Enable TLS server (provide cert and key paths):
  - `set DSIP_TLS=1`
  - `set DSIP_TLS_CERT=path\to\server.crt`
  - `set DSIP_TLS_KEY=path\to\server.key`
- Enable client-auth (mTLS):
  - `set DSIP_TLS_REQUIRE_CLIENT=1`
  - `set DSIP_TLS_CA=path\to\ca.crt`

## Observability
- Metrics (Prometheus format): http://127.0.0.1:<port+1000>/metrics
  - Planner default: 9101 -> 10101
  - Worker1 default: 9102 -> 10102
  - Worker2 default: 9103 -> 10103
  - Critic default: 9104 -> 10104
- Scrape via CLI:
  - `python tools/dsipctl.py metrics scrape planner`
- Logs: `logs/<agent>.jsonl`
- Artifacts: `artifacts/<task_id>/`

## CLI overview
- Peers: `python tools/dsipctl.py peers`
- Reputation:
  - `python tools/dsipctl.py rep show all [--capability research|summarize|verify]`
  - `python tools/dsipctl.py rep bump <agent> <key> <amount> [--capability cap]`
- CAS GC: `python tools/dsipctl.py cas gc --ttl-days 7`
- DLQ:
  - `python tools/dsipctl.py dlq list [agent|all]`
  - `python tools/dsipctl.py dlq replay <agent> [--max N]`
- Idempotency: `python tools/dsipctl.py idp show <agent>`
- Tasks: `python tools/dsipctl.py task cancel <to_agent> <task_id> [--from-agent planner] [--reason txt]`
- Leases:
  - `python tools/dsipctl.py leases show`
  - `python tools/dsipctl.py leases expire <task_id> <stage>`
  - `python tools/dsipctl.py leases clean [--expired]`
  - `python tools/dsipctl.py leases wait <task_id> [--stage research|summarize] [--timeout 120]`

## Smoke test
- `python tools/smoke.py`
- Scrapes metrics and runs a short cycle; check `artifacts/` and `logs/` afterwards.

## Tuning (selected env vars)
- Reliability: `DSIP_RETRY_INTERVAL`, `DSIP_RETRY_MAX`, `DSIP_RETRY_JITTER`, `DSIP_RETRY_BACKOFF_MAX`, `DSIP_IDP_TTL`
- Lease: `DSIP_LEASE_TTL`
- Scoring: `DSIP_REP_WEIGHT`, `DSIP_CAP_WEIGHT`
- Reputation: `DSIP_REP_HALFLIFE`, `DSIP_REP_NORM`
- Discovery: `DSIP_DISCOVERY`, `DSIP_STALE_SEC`, `DSIP_HEARTBEAT_INTERVAL`
- Metrics: `DSIP_METRICS_PORT`
- Artifacts: `DSIP_ART_TTL_DAYS`

## Tips
- To test quorum decisively, start 3 critics and set `DSIP_VERIFY_QUORUM=2` on the planner.
- Use `leases wait` to script end-to-end CI checks for task completion.
- Use CAS GC to manage disk usage over time.
