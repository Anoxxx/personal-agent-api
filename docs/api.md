# API reference

The gateway listens on `http://127.0.0.1:8787`. Every route except `/health` needs the bearer key from `.env`.

```sh
export PAA_API_KEY="$(grep '^PAA_API_KEY=' .env | cut -d= -f2-)"
```

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Liveness check, no key needed |
| `GET` | `/v1/agents` | The catalog with each agent's route |
| `GET` | `/v1/models` | Agents you can call right now |
| `POST` | `/v1/chat/completions` | Ask an agent and wait for the answer |
| `POST` | `/v1/jobs` | Ask an agent and return at once |
| `GET` | `/v1/jobs/{id}` | Check a job |

## Two ways to ask

Both endpoints create a job. They differ in how long the call waits.

- **Chat** waits up to `PAA_WAIT_SECONDS`, 180 by default. It suits bridge and API routes, shown as mode `direct`, that answer within a few minutes.
- **Jobs** return `202` straight away. They suit connector agents, manual agents and long tasks.

Two clocks apply.

- **Local wait** is how long a chat call holds the connection. When it ends, chat returns `504` with `wait_timeout`, and the job keeps going. Check it by ID.
- **Job expiry** is how long a job may stay open, `PAA_JOB_SECONDS`, one hour by default. An open job that reaches it becomes `expired` with `job_expired`.

The gateway never retries a job. Do not retry automatically either, since a retry sends a second request to your agent.

## Agents and models

### `GET /v1/agents`

Lists all 42 catalog setups under 41 IDs, plus `demo` and your custom agents. The response has `source`, `as_of` and a `data` list. Each entry in `data` looks like this.

```json
{
  "id": "muse",
  "setups": ["Muse Wonder", "Muse Spark"],
  "available_mode": "direct",
  "configured": true,
  "mode": "direct",
  "session_id": true
}
```

| Field | Meaning |
| --- | --- |
| `id` | The ID to use as `model` or `agent` |
| `setups` | Leaderboard setups this ID covers |
| `available_mode` | How this agent can connect: `direct`, `pull`, `push` or `manual` |
| `configured` | Whether a route is set up in `.env` or `agents.toml` |
| `mode` | The active route, or `null` |
| `session_id` | Whether requests to this agent accept `session_id` |

A catalog entry is a listing. Only a configured route can receive requests.

### `GET /v1/models`

Returns the configured routes in OpenAI list format. This includes `demo`, direct agents, connector agents, manual agents from `PAA_MANUAL` and custom agents.

```json
{"object": "list", "data": [{"object": "model", "id": "demo", "owned_by": "local", "created": 0, "mode": "demo"}]}
```

Each entry's `mode` is `demo`, `direct`, `pull`, `push` or `manual`.

## `POST /v1/chat/completions`

A text subset of OpenAI Chat Completions.

```sh
curl -s http://127.0.0.1:8787/v1/chat/completions \
  -H "Authorization: Bearer $PAA_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: plan-friday-001" \
  -d '{
    "model": "muse",
    "session_id": "my-app",
    "messages": [{"role": "user", "content": "Plan my Friday evening."}]
  }'
```

| Field | Rule |
| --- | --- |
| `model` | A configured agent ID |
| `messages` | Exactly one message with `role` set to `user` and text `content`, up to 16000 characters |
| `session_id` | Optional. 1 to 64 letters, digits or hyphens. Accepted for `muse`, `openclaw`, `hermes`, `nanobot` and `zeroclaw` only |
| `stream` | Optional. Must be `false` |

Any other field is rejected, including tools and generation settings. Send only the new message. The agent keeps its own history and memory, and `session_id` picks which conversation continues.

The response is a `chat.completion` object. The answer is in `choices[0].message.content`. The response also carries `job_id` and `mode`.

If the wait runs out, the response is `504` and the error object includes the job ID.

```json
{"error": {"message": "Check the job before resubmitting.", "type": "...", "code": "wait_timeout", "job_id": "job_3f2a..."}}
```

If the job fails, the response is `502` with the job's error code. If it expires, the response is `504` with `job_expired`. Both include `job_id`.

## `POST /v1/jobs`

```sh
curl -s http://127.0.0.1:8787/v1/jobs \
  -H "Authorization: Bearer $PAA_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: inbox-sweep-001" \
  -d '{"agent": "duet", "prompt": "Summarize unread email from today."}'
```

| Field | Rule |
| --- | --- |
| `agent` | A configured agent ID |
| `prompt` | The text to send, up to 16000 characters |
| `session_id` | Optional. Same rules as chat |

The response is `202` with the job.

```json
{"id": "job_3f2a...", "status": "queued", "agent": "duet", "reply": null, "error": null}
```

Jobs also carry fields such as `mode`, `session_id`, `created_at` and `expires_at`. A job with `mode` set to `manual` holds a note typed by a person through `paa manual`.

## `GET /v1/jobs/{id}`

```sh
curl -s http://127.0.0.1:8787/v1/jobs/job_3f2a... -H "Authorization: Bearer $PAA_API_KEY"
```

Poll every few seconds until `status` is `completed`, `failed` or `expired`.

| Status | Meaning |
| --- | --- |
| `queued` | Waiting for a pull agent to call `claim_job` or for you to run `paa manual` |
| `running` | The gateway is sending the request to the agent |
| `waiting` | The agent or operator has the job, and the answer has not arrived yet |
| `completed` | `reply` holds the answer |
| `failed` | `error` holds a code |
| `expired` | The job did not finish within `PAA_JOB_SECONDS` |

Common error codes.

| Code | Meaning |
| --- | --- |
| `upstream_unreachable` | The gateway could not connect to the upstream. Nothing was delivered. Applies to every route |
| `delivery_unknown` | The connection broke mid-request or the gateway restarted. The agent may have acted |
| `delivery_failed` | The upstream reported that delivery failed |
| `unexpected_ack` | Grok Bot answered with a success status other than `200` |
| `upstream_http_<status>` | The upstream returned this HTTP status |
| `upstream_cancelled` | The upstream cancelled or superseded the request |
| `invalid_response` | The upstream reply did not match the expected format |
| `job_expired` | The job ran past its lifetime |

## Idempotency

Both `POST` endpoints accept an `Idempotency-Key` header of 1 to 128 printable ASCII characters without spaces.

- The same key with the same data returns the existing job. Nothing is sent again.
- The same key with different data returns `409`.
- The gateway forgets a key when it deletes the job, `PAA_RETENTION_SECONDS` after the job ends.

Use a new key for each new request, and reuse it only when you repeat the same request.

## Timing and storage

| Variable | Default | Meaning |
| --- | --- | --- |
| `PAA_WAIT_SECONDS` | `180` | How long a chat call waits |
| `PAA_JOB_SECONDS` | `3600` | How long a job may stay open before it expires |
| `PAA_RETENTION_SECONDS` | `86400` | How long finished jobs are kept |
| `PAA_DB` | `.paa/jobs.sqlite3` | The job database |

The database stores prompts and replies as plain text. On POSIX systems such as macOS and Linux, the gateway refuses to use it if other users can read it. On other systems, protect the file yourself.

If `paa serve` stops while a direct request is in flight, that job becomes `failed` with `delivery_unknown` on the next start. The gateway never resends it, because the agent may already have acted. Queued and waiting jobs keep their state until they expire.

A push job whose delivery is uncertain stays `waiting` and never becomes `delivery_unknown`. It ends when the agent replies or the job expires.

## Errors

Application errors use the same shape, with `message`, `type` and `code` inside an `error` object.

| Status | Code | When |
| --- | --- | --- |
| `400` | `invalid_request` | The body breaks a rule above, such as two messages, `stream: true`, tools, or `session_id` for an agent without sessions |
| `401` | `unauthorized` | The bearer key is missing or wrong |
| `404` | `unknown_agent` | The ID is not in the catalog or your custom agents |
| `404` | `job_not_found` | No stored job has this ID |
| `409` | `not_configured` | The agent is in the catalog and has no route yet |
| `409` | `idempotency_conflict` | The `Idempotency-Key` belongs to a different request |
| `410` | `gone` | The job was deleted while a chat call was waiting |
| `502` | Job error code | The chat job failed |
| `504` | `wait_timeout` or `job_expired` | The chat wait ran out or the job expired. Check `error.job_id` |

## Python SDK

```python
import os
import time

import httpx
from openai import OpenAI

base = "http://127.0.0.1:8787"
key = os.environ["PAA_API_KEY"]

# Chat, for agents that answer quickly
client = OpenAI(base_url=base + "/v1", api_key=key, timeout=200, max_retries=0)
reply = client.chat.completions.create(
    model="demo",
    messages=[{"role": "user", "content": "hello"}],
)
print(reply.choices[0].message.content)

# Jobs, for slow or connector agents
headers = {"Authorization": "Bearer " + key, "Idempotency-Key": "demo-job-001"}
job = httpx.post(
    base + "/v1/jobs", headers=headers, json={"agent": "demo", "prompt": "hello"}
).json()
while job["status"] not in ("completed", "failed", "expired"):
    time.sleep(2)
    job = httpx.get(f"{base}/v1/jobs/{job['id']}", headers=headers).json()
print(job["status"], job["reply"] or job["error"])
```

Pass `session_id` through the SDK with `extra_body={"session_id": "my-app"}`. Keep the client timeout longer than `PAA_WAIT_SECONDS`, and keep `max_retries=0`.

Runnable versions are in [examples/openai_client.py](../examples/openai_client.py) for chat and [examples/job.py](../examples/job.py) for jobs. Run `python examples/job.py demo 'hello'`, or `python examples/job.py --resume JOB_ID` to check an earlier job.
