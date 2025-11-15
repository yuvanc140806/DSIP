# DSIP v0 Specification

## Goals
- Enable decentralized, self-organizing agent collaboration via standard messages.
- Keep v0 simple: JSON over newline-delimited frames (JSONL) with UTF-8, no crypto.

## Transport (v0)
- Medium: JSONL over TCP. Each message is a single-line JSON object terminated by "\n".
- Encoding: UTF-8.
- Retries/backoff and QoS are out of scope for v0 (agents implement their own policies).

## Addressing and Identity
- `agent_id`: opaque string (uuid recommended).
- `capabilities`: list of short strings describing skills (e.g., "plan", "search", "summarize").
- Discovery is transport-specific (v0 assumes static host/port or manual registration; Phase 4 adds mDNS/DHT).

## Envelope
- Fields:
  - `msg_id` (string, uuid)
  - `type` (enum): TASK_BROADCAST | TASK_BID | CONTEXT_SHARE | WORK_SUBMIT | VERIFY_REQUEST | ACK | ERROR | HELLO | WELCOME
  - `from` (string, agent_id)
  - `to` (string | null). Null for broadcasts.
  - `timestamp` (RFC3339 string)
  - `ttl` (integer, seconds, optional)
  - `correlation_id` (string, for replies/threads, optional)
  - `reply_to` (string agent_id, optional)
  - `payload` (object), validated by the type schema

## Handshake
- Client sends HELLO:
  - `agent_id`, `name`, `version`, `capabilities`, `meta` (optional)
- Server replies WELCOME:
  - `server_id`, `session_id`, `accepted` (bool), `reason` (optional), `features`

## Message Types (payload shapes)
- TASK_BROADCAST
  - `task_id` (uuid)
  - `goal` (string)
  - `requirements` (array of strings)
  - `artifacts` (array of URIs or opaque refs, optional)

- TASK_BID
  - `task_id`
  - `bidder_id`
  - `confidence` (0..1)
  - `estimated_cost` (number, optional)
  - `estimated_time_sec` (integer, optional)
  - `rationale` (string, optional)

- CONTEXT_SHARE
  - `task_id`
  - `context` (object)
  - `artifacts` (array of URIs/refs, optional)

- WORK_SUBMIT
  - `task_id`
  - `stage` (string)
  - `result` (object)
  - `artifacts` (array of URIs/refs, optional)

- VERIFY_REQUEST
  - `task_id`
  - `criteria` (array of strings)
  - `target_msg_id` (string, the message being verified)

- ACK
  - `ok` (bool)
  - `note` (string, optional)

- ERROR
  - `code` (string, e.g., INVALID_SCHEMA | UNAUTHORIZED | NOT_FOUND | INTERNAL)
  - `message` (string)
  - `details` (object, optional)

## Error Codes
- INVALID_SCHEMA, UNAUTHORIZED, NOT_FOUND, CONFLICT, TIMEOUT, INTERNAL

## Versioning
- `type` is stable per minor version; payloads may add optional fields.
- Envelope includes no `version` field; versioning is by transport/session and schema set.

## Security (out of scope for v0)
- No signatures or encryption in v0. Future versions may add signatures and key exchange.

## Compliance
- A DSIP v0 agent MUST:
  - Validate envelope and payload JSON against the published schemas.
  - Include `msg_id`, `type`, `from`, `timestamp`, and `payload`.
  - Use `correlation_id` when replying to a specific message.
