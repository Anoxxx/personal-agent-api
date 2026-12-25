# Personal Agent API

Personal Agent API is a local gateway for calling personal agents you already use. It runs on your machine and offers one HTTP API with OpenAI-style chat and a small jobs API.

Your existing agent keeps its own account, memory and connected apps, as far as its provider allows. The gateway never substitutes a base model for it. Each agent connects in one of three ways.

- **Bridge or API routes** call the agent's own API or a bridge you run.
- **Connector routes** work only if the provider lets your agent use your MCP server or webhook.
- **Manual routes** hand the prompt to you. The reply is a note that a person types.

Only the offline `demo` agent is on by default. You turn on each other route yourself.

## Quick start

You need Python 3.11 or later.

```sh
git clone https://github.com/Anoxxx/personal-agent-api.git
cd personal-agent-api
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
paa demo
```

Look for `Local demo passed` and `Echo: hello`. This command runs a temporary gateway on a free loopback port. It checks authentication, sends a message and reads the saved job. It skips your configuration, uses no agent account and cleans up when it finishes.

## Keep the gateway running

To try your own requests, stay in the same terminal and run the following commands.

```sh
paa init
paa doctor
paa serve
```

`paa doctor` lists local routes. Review them before starting the gateway.

`paa init` writes `.env` with a random `PAA_API_KEY` and `PAA_DEMO=1`. It never overwrites an existing `.env`. `paa serve` listens on `127.0.0.1:8787`.

Open a second terminal, activate the same environment and try the demo.

```sh
cd personal-agent-api
source .venv/bin/activate
paa ask demo 'hello'
```

You should see `Echo: hello`. If your shell cannot find `paa`, run `.venv/bin/paa` instead.

## Call the API

In the second terminal, load only the key line from `.env`. Never `source` the file.

```sh
export PAA_API_KEY="$(grep '^PAA_API_KEY=' .env | cut -d= -f2-)"

curl -s http://127.0.0.1:8787/v1/chat/completions \
  -H "Authorization: Bearer $PAA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "demo", "messages": [{"role": "user", "content": "hello"}]}'
```

To use the OpenAI Python SDK, install it into the same environment.

```sh
python -m pip install openai
```

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8787/v1",
    api_key=os.environ["PAA_API_KEY"],
    timeout=200,
    max_retries=0,
)
reply = client.chat.completions.create(
    model="demo",
    messages=[{"role": "user", "content": "hello"}],
)
print(reply.choices[0].message.content)
```

The same call is in [examples/openai_client.py](examples/openai_client.py). Run it with `python examples/openai_client.py demo`.

For slow agents, [examples/job.py](examples/job.py) submits a job, prints its ID at once and checks for the reply. Run `python examples/job.py demo 'hello'`. To check an earlier job, run `python examples/job.py --resume JOB_ID`.

The gateway attempts delivery at most once per job. Keep `max_retries=0` so the SDK does not retry either. Agents, bridges and callers can still repeat an action, so check a job by ID before you send it again.

## Supported agents

There are 12 built-in route IDs. Manual mode covers the rest of the catalog.

| Agent | ID | Route | Main limits |
| --- | --- | --- | --- |
| Muse Spark, Muse Wonder | `muse` | Bridge, [muse-proxy](https://github.com/uezo/muse-proxy) | Personal, non-commercial SDK token. Cannot pick the variant |
| OpenAI Dots | `dots` | Bridge, [dots-bridge](https://github.com/uezo/dots-bridge) | Needs MCP Events, OAuth and a public HTTPS URL for the bridge |
| OpenClaw | `openclaw` | API | The token has full owner access |
| Hermes Agent | `hermes` | API | Turn on the Hermes API server first |
| nanobot | `nanobot` | API | Only versions that still ship `nanobot serve` |
| Letta | `letta` | API | One existing agent per route. No `session_id` |
| ZeroClaw | `zeroclaw` | API | Needs a paired gateway token. Transport tested only |
| Claude Duet | `duet` | Connector, pull | Paid plan. Answers only when asked or on a routine |
| Town | `town` | Connector, pull | Custom MCP needs a paid or team plan |
| Gemini Spark | `gemini-spark` | Connector, pull | Needs an OAuth proxy you supply. Experimental |
| Poke | `poke` | Connector, push | Needs a V2 API key and an MCP integration |
| Grok Bot | `grok-bot` | Connector, push | Routine webhook. Custom MCP setup depends on your Bot |
| Instinct | `instinct` | Manual | Terms forbid bots. Never copy its answers |
| Hark Pro | `hark-pro` | Manual | No built-in route |
| Manus Cue | `manus-cue` | Manual | No built-in route |

The [catalog](src/personal_agent_api/catalog.json) lists all 42 setups from [MatrAIx’s PersonalAgentEval leaderboard](https://personalagenteval.com/leaderboard/) as of 24 December 2026. Any catalog ID can use manual mode. Some entries, such as Mem0, Supermemory and Atomic Agents, are memory tools or frameworks. They have no standalone agent for the gateway to call.

To connect an agent that has no built-in route, describe it in `agents.toml`. A custom agent can use an OpenAI-compatible endpoint, an MCP inbox or a webhook. See [Custom agents](docs/setup.md#custom-agents).

## Verification status

- Tests drive the gateway with the real OpenAI Python SDK and the FastMCP client in separate processes.
- Optional tests run the real dots-bridge at `46010a7` and muse-proxy at `627fbfb`, with a simulated assistant and device.
- An isolated OpenClaw 2026.12.19 with a local scripted model kept history within one session and kept two session IDs apart.
- The ZeroClaw route has only a transport test against a simulated gateway.
- No test has used a live vendor account. Connector routes have not been tried with Claude, Town, Gemini, Poke or Grok accounts.

## Documentation

- [Setup guide](docs/setup.md) covers each route, connectors, manual mode and custom agents.
- [API reference](docs/api.md) covers endpoints, jobs, timeouts and errors.
- [Security](SECURITY.md) explains what the gateway protects and what it cannot.
- [Contributing](CONTRIBUTING.md) explains how to run the checks.

## Know the limits

- Your agent acts with your accounts. Anyone holding `PAA_API_KEY` can send it requests.
- Provider terms still apply. Some allow only personal, non-commercial use or forbid automation.
- muse-proxy and dots-bridge are unofficial community projects. Providers may change or block them.
- Replies from manual routes are written by a person. Their jobs have `mode` set to `manual`.
- This project is not affiliated with or endorsed by any provider listed above.

## License

[MIT](LICENSE)
