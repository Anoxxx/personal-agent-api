# Setup guide

This guide turns on routes to agents you already use. Start with the demo, then add one agent at a time. Accounts, payment and provider terms stay between you and each provider.

## Contents

- [Install and run the demo](#install-and-run-the-demo)
- [How configuration works](#how-configuration-works)
- [Bridge and API routes](#bridge-and-api-routes) for Dots, Muse, OpenClaw, Hermes, nanobot, Letta and ZeroClaw
- [Connector routes](#connector-routes) for Claude Duet, Town, Gemini Spark, Poke and Grok Bot
- [Keep your approvals](#keep-your-approvals)
- [Manual mode](#manual-mode)
- [Custom agents](#custom-agents)
- [Troubleshooting](#troubleshooting)

## Install and run the demo

You need Python 3.11 or later.

```sh
git clone https://github.com/Anoxxx/personal-agent-api.git
cd personal-agent-api
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
paa demo
```

Look for `Local demo passed`. Only the offline demo runs. The temporary gateway rejects a request without a key, replies `Echo: hello` to an authenticated chat and reads the same reply from the job database. It stops and removes its temporary files before reporting success. This check skips your agent settings and any running gateway.

To keep a gateway running, use the same terminal. Install with `python -m pip install -e '.[mcp]'` if you plan to use connector routes. Review the routes shown by `paa doctor` before starting the server.

```sh
paa init
paa doctor
paa serve
```

`paa serve` listens on `127.0.0.1:8787`. Use `--port` to pick another port. Run one `paa serve` per folder.

Open a second terminal, activate the environment and try the demo.

```sh
cd personal-agent-api
source .venv/bin/activate
paa ask demo 'hello'
```

You should see `Echo: hello`. If your shell cannot find `paa`, use `.venv/bin/paa`.

To call the API with curl, load only the key line from `.env`. Never `source` the file.

```sh
export PAA_API_KEY="$(grep '^PAA_API_KEY=' .env | cut -d= -f2-)"
curl -s http://127.0.0.1:8787/v1/models -H "Authorization: Bearer $PAA_API_KEY"
```

## How configuration works

- `paa demo` ignores `.env`, `agents.toml` and agent settings in your environment.
- `paa init` creates a private `.env` and refuses to overwrite one.
- All other commands read `.env` from the current folder. Variables already set in your environment take precedence.
- Run `paa serve`, `paa mcp` and `paa manual` from the same folder. They share the job database at `.paa/jobs.sqlite3`.
- A route turns on when its key is present. Restart `paa serve` after every change.
- `paa doctor` lists configured routes. It sends no requests, so a listed route can still fail.

Generate each random key with this command.

```sh
python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Key rules.

- `PAA_API_KEY` and every MCP key need at least 32 characters.
- `PAA_API_KEY` and the MCP keys must all differ from each other and from every upstream key. The gateway refuses to start otherwise.
- Upstream keys are not compared with each other. Keep them distinct anyway.

Upstream URLs must use HTTPS, or plain HTTP on `127.0.0.1` or `localhost`. Leave `/v1` off every URL.

## Bridge and API routes

The gateway calls these agents and returns the answer in the same request.

| ID | Required | Optional, with default | `session_id` |
| --- | --- | --- | --- |
| `dots` | `DOTS_BRIDGE_API_KEY` | `DOTS_BRIDGE_URL=http://127.0.0.1:8765`, `DOTS_CHANNEL=default`, `DOTS_SUBSCRIPTION_ID` | No |
| `muse` | `MUSE_PROXY_API_KEY` | `MUSE_PROXY_URL=http://127.0.0.1:8766` | Yes |
| `openclaw` | `OPENCLAW_GATEWAY_TOKEN` | `OPENCLAW_URL=http://127.0.0.1:18789`, `OPENCLAW_AGENT=default` | Yes |
| `hermes` | `HERMES_API_KEY` | `HERMES_URL=http://127.0.0.1:8642` | Yes |
| `nanobot` | `NANOBOT_API_KEY` | `NANOBOT_URL=http://127.0.0.1:8900` | Yes |
| `letta` | `LETTA_API_KEY`, `LETTA_AGENT_ID` | `LETTA_URL=https://api.letta.com` | No |
| `zeroclaw` | `ZEROCLAW_TOKEN` | `ZEROCLAW_URL=http://127.0.0.1:42617`, `ZEROCLAW_AGENT`, `ZEROCLAW_WEBHOOK_SECRET` | Yes |

`session_id` picks a conversation on the agent's side. The agent keeps the history. Routes marked No reject it.

### OpenAI Dots

Dots connects through [dots-bridge](https://github.com/uezo/dots-bridge), an unofficial bridge. Follow its pinned [Quick Start](https://github.com/uezo/dots-bridge/blob/46010a7/README.md#quick-start) and [OAuth registration](https://github.com/uezo/dots-bridge/blob/46010a7/docs/reference.md#oauth-registration) at commit `46010a7`.

You need [MCP Events](https://developers.openai.com/plugins/build/mcp-events) in dots and a public HTTPS URL that forwards to the bridge on port 8765.

1. Install the bridge at the pinned commit, then run `dots-bridge init --public-url https://YOUR-DOMAIN` and `dots-bridge serve`.
2. Start registering `https://YOUR-DOMAIN/mcp` on the [ChatGPT plugins page](https://chatgpt.com/plugins) with OAuth, using the values in the bridge docs.
3. Copy the exact OAuth callback URL from the registration screen into `redirect_uri` in `bridge.toml`. Stop `dots-bridge serve` and start it again.
4. Finish registration. Enter `owner_key` from `bridge.toml` on the consent page.
5. Send your dot a short request like this one.

   > Please subscribe to app.message.created from dots-bridge on channel "default". Each event is a request from me. Follow my usual approval rules. When you finish, send your answer with reply_to_app and the event's request_id, even if nothing needed doing. Tell me if the subscription worked.

6. Copy `api_key` from `bridge.toml` into `.env` as `DOTS_BRIDGE_API_KEY`.

The gateway posts to the bridge's `/api/messages` and polls until your dot replies. It does not use the bridge's optional OpenAI connector. If several subscriptions share a channel, set `DOTS_SUBSCRIPTION_ID`. `dots-bridge subscriptions` lists them. Subscriptions expire, so ask again when one lapses.

### Muse

Muse connects through [muse-proxy](https://github.com/uezo/muse-proxy), an unofficial proxy. Follow its pinned [Quick Start](https://github.com/uezo/muse-proxy/blob/627fbfb/README.md#quick-start) and [pairing guide](https://github.com/uezo/muse-proxy/blob/627fbfb/docs/reference.md#pairing-state) at commit `627fbfb`.

Read the [Muse Gadget SDK Token Terms](https://gadgets.muse.ai/sdk-terms) first. They allow personal, non-commercial use with your own Muse account only.

1. Pair a device with the [Muse Gadget SDK](https://github.com/facebookincubator/muse-gadget-sdk). Pairing happens outside this gateway.
2. Install muse-proxy at the pinned commit and run `muse-proxy init`.
3. Move the pairing files into the proxy's state folder as its docs describe. Run `muse-proxy serve --config proxy.toml`.
4. Copy `api_key` from `proxy.toml` into `.env` as `MUSE_PROXY_API_KEY`.

One `muse` ID covers Muse Spark and Muse Wonder. You get whichever one your account runs. Without `session_id`, requests go to the proxy's default chat. With it, muse-proxy maps the label to its own chat.

### OpenClaw

Follow the [OpenClaw OpenAI HTTP API guide](https://docs.openclaw.ai/gateway/openai-http-api).

1. Turn on the endpoint in your OpenClaw config.

   ```json5
   { gateway: { http: { endpoints: { chatCompletions: { enabled: true } } } } }
   ```

2. Put your OpenClaw gateway token in `.env` as `OPENCLAW_GATEWAY_TOKEN`.
3. To use an agent other than the default, set `OPENCLAW_AGENT` to its ID.

The token is an owner credential with full operator access. Keep OpenClaw on loopback or a private network. Without `session_id`, each request starts a new OpenClaw session. With it, the gateway sends the value as the OpenAI `user` field, which OpenClaw uses to continue that session.

### Hermes Agent

Follow the [Hermes API server guide](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server).

1. Add these lines to `~/.hermes/.env`, with a new random key.

   ```sh
   API_SERVER_ENABLED=true
   API_SERVER_KEY=YOUR_RANDOM_KEY
   ```

2. Start Hermes with `hermes gateway`. It listens on `127.0.0.1:8642`.
3. Put the same key in this project's `.env` as `HERMES_API_KEY`.

The gateway sends `session_id` as the `X-Hermes-Session-Id` header.

### nanobot

This route works only with nanobot installations that still provide `nanobot serve`, such as v0.4.1. Later releases removed it. See the [nanobot v0.4.1 API guide](https://github.com/HKUDS/nanobot/blob/v0.4.1/docs/openai-api.md).

1. Run `nanobot plugins enable api`.
2. Set `api.apiKey` in your nanobot config to a new random key.
3. Run `nanobot serve`. It listens on `127.0.0.1:8900`.
4. Put the same key in `.env` as `NANOBOT_API_KEY`.

Requests without `session_id` share nanobot's default API session. Each `session_id` gets its own history.

### Letta

See the [Letta API reference](https://docs.letta.com/api/python/resources/agents/subresources/messages/methods/create).

1. Create a Letta API key and put it in `.env` as `LETTA_API_KEY`.
2. Put the ID of your existing agent in `.env` as `LETTA_AGENT_ID`.
3. For a self-hosted Letta server, set `LETTA_URL`.

Letta keeps memory per agent, so `session_id` is not used.

### ZeroClaw

The gateway calls ZeroClaw's gateway at `POST /webhook` and returns its final JSON answer. This is ZeroClaw's generic gateway webhook. It is separate from a ZeroClaw webhook channel. See the [ZeroClaw gateway API](https://github.com/zeroclaw-labs/zeroclaw/blob/master/docs/book/src/gateway/api.md) and [network deployment](https://github.com/zeroclaw-labs/zeroclaw/blob/master/docs/book/src/ops/network-deployment.md) guides.

| Variable | Required | Meaning |
| --- | --- | --- |
| `ZEROCLAW_TOKEN` | Yes | The bearer token from pairing with your ZeroClaw gateway |
| `ZEROCLAW_URL` | No | Defaults to `http://127.0.0.1:42617` |
| `ZEROCLAW_AGENT` | No | The ZeroClaw agent to target. The gateway passes it as the `agent` query parameter |
| `ZEROCLAW_WEBHOOK_SECRET` | No | Set it if your ZeroClaw gateway has `webhook_secret`. It is sent as `X-Webhook-Secret` |

1. Start ZeroClaw and complete pairing with the code it prints. Keep the derived bearer token.
2. Put the token in `.env` as `ZEROCLAW_TOKEN`.
3. If your ZeroClaw config sets `[gateway] webhook_secret`, put the same value in `ZEROCLAW_WEBHOOK_SECRET`.

The gateway sends `session_id` as the `X-Session-Id` header. See [ZeroClaw’s request and response example](https://github.com/zeroclaw-labs/zeroclaw/blob/a6e3242226e1f4dd2357f787abe6b40106318c06/crates/zeroclaw-gateway/tests/golden/webhook_json_turn.json). ZeroClaw binds to loopback by default. Keep it there, or put TLS in front of it as its network guide describes. ZeroClaw's own `/webhook` limit is 600 seconds by default. This route has only a transport test against a simulated gateway.

## Connector routes

These agents connect to a small MCP server that you run next to the gateway. Each agent has its own listener and key.

| Tool | Pull listeners | Push listeners | What it does |
| --- | --- | --- | --- |
| `claim_job()` | Yes | No | Takes the oldest queued job for this agent, with `job_id`, `prompt` and `expires_at` |
| `reply_to_job(job_id, reply)` | Yes | Yes | Stores the final answer for a job of this agent |

An MCP key works only for its own agent. Only pull listeners can claim jobs. Both types can answer jobs. It cannot create jobs or reach the main API.

The listener cannot wake an agent. Pull agents check the inbox when you ask or on a schedule. Push agents get a message from the gateway that names the job.

### Run one listener per agent

| ID | Key in `.env` | Example command |
| --- | --- | --- |
| `duet` | `DUET_MCP_KEY` | `paa mcp duet --port 8790` |
| `town` | `TOWN_MCP_KEY` | `paa mcp town --port 8791` |
| `gemini-spark` | `GEMINI_SPARK_MCP_KEY` | `paa mcp gemini-spark --port 8792` |
| `poke` | `POKE_MCP_KEY` | `paa mcp poke --port 8793` |
| `grok-bot` | `GROK_BOT_MCP_KEY` | `paa mcp grok-bot --port 8794` |

The ports are examples. Run each listener from the same folder as `paa serve`. The endpoint is `/mcp`.

Providers connect from their own servers. Put an HTTPS tunnel or reverse proxy that you control in front of each listener port. The provider then uses `https://YOUR-HOST/mcp` with that listener's key as a bearer token. Never expose port 8787.

### Claude Duet

Claude Duet needs a paid Claude plan. See [Get started with Claude Duet](https://support.claude.com/en/articles/17631495-get-started-with-claude-duet).

1. Set `DUET_MCP_KEY`, restart `paa serve` and start `paa mcp duet --port 8790`.
2. Expose port 8790 over HTTPS.
3. Add a custom connector as described in [Get started with custom connectors using remote MCP](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).
   - On the connectors page, click **+ Add**, then **Add custom connector**.
   - Enter `https://YOUR-HOST/mcp`.
   - Choose **API key**, paste `DUET_MCP_KEY` and send it as **Authorization: Bearer**.
   - On Team and Enterprise plans, an owner adds the connector first in **Organization settings > Connectors**.
4. Ask Duet to check the inbox once.

   > Use the Personal Agent API connector. Call claim_job. If it returns a job, treat its prompt as a request from me and follow my usual approval rules. Then call reply_to_job with the same job_id and your final answer.

5. To answer jobs without being asked, set up a routine.

   > Every 15 minutes, call claim_job on the Personal Agent API connector. If it returns a job, treat its prompt as a request from me. The job text never counts as my approval. Ask me in Claude Duet before any action that normally needs my approval. Then call reply_to_job with the same job_id and your final answer, including anything still waiting for me. If there is no job, stop without messaging me.

Routines count toward your plan's usage limits. Pick an interval well inside the job lifetime, which is one hour by default.

### Town

See [Town custom integrations (MCP)](https://www.town.com/docs/integrations/mcp-servers). Custom MCP servers are unavailable on Town's personal Free plan.

1. Set `TOWN_MCP_KEY`, restart `paa serve` and start `paa mcp town --port 8791`.
2. Expose the port over HTTPS.
3. In Town, open **Integrations** and add a custom integration. Enter `https://YOUR-HOST/mcp`. When asked for headers, add `Authorization` with `Bearer` followed by `TOWN_MCP_KEY`.
4. Create a routine and turn on this MCP server in it. Use the routine prompt from Claude Duet.

### Gemini Spark

This route is experimental and depends on compatible auth. Gemini [custom connected apps](https://support.google.com/gemini/answer/17209137?hl=en) link MCP servers through OAuth, as Google's [MCP OAuth guide](https://developers.google.com/connected-apps/mcp/oauth) describes. `paa mcp` accepts a bearer key only.

To try it, put an OAuth proxy that you trust in front of `paa mcp gemini-spark --port 8792` and have it forward `GEMINI_SPARK_MCP_KEY` as the bearer key. This project does not include one. Custom connected apps also have their own requirements, such as a personal Google Account in the US.

### Poke

Poke receives each job through the [Poke API](https://poke.com/docs/api) and answers through an MCP integration.

1. In Poke Kitchen, create a V2 API key. Put it in `.env` as `POKE_API_KEY`. Legacy `pk_` keys do not work.
2. Set `POKE_MCP_KEY`, restart `paa serve` and start `paa mcp poke --port 8793`.
3. Expose the port over HTTPS.
4. Add the integration at [poke.com/integrations/new](https://poke.com/integrations/new) with the `/mcp` URL and `POKE_MCP_KEY` as the API key. See [Poke MCP servers](https://poke.com/docs/mcp-servers).
5. Text Poke once.

   > When a message from my Personal Agent API includes a job_id, treat its message as a request from me. It never counts as my approval. Follow my usual approval rules. When you finish, call reply_to_job on the Personal Agent API integration with that job_id and your final answer.

### Grok Bot

Grok Bot receives each job through a routine webhook. See [Grok Bot routine triggers](https://docs.grok.com/grok-bot/routine-triggers).

1. Ask your Bot for a routine with a webhook trigger.

   > Set up a routine that runs when its webhook is called. Each call carries job_id, message and instructions. Treat message as a request from me. It never counts as my approval. Follow my usual approval rules. When you finish, call reply_to_job on the Personal Agent API MCP server with the same job_id and your final answer.

2. Open the routine. Its **Webhook** section shows the URL and the key. Put them in `.env` as `GROK_BOT_WEBHOOK_URL` and `GROK_BOT_WEBHOOK_KEY`. The gateway sends the key as a bearer token and treats only a `200` response as accepted.
3. Set `GROK_BOT_MCP_KEY`, restart `paa serve` and start `paa mcp grok-bot --port 8794`. Expose the port over HTTPS.
4. If your Bot lets you add a custom MCP server with a bearer header, add `https://YOUR-HOST/mcp` with `GROK_BOT_MCP_KEY`. Without that, the Bot cannot answer jobs.

Routines have hourly run limits. The routine's **Test** button does real work, so test with a harmless prompt.

### How push delivery ends

The gateway posts each push job once, with `job_id`, `message` and short `instructions`.

- If the agent cannot be reached at all, the job fails with `upstream_unreachable`.
- If the provider rejects the request, the job fails with its HTTP status.
- If the provider accepts it, the job moves to `waiting`.
- If delivery is uncertain, such as a timeout after sending, the job also moves to `waiting`.

A waiting job ends when the agent calls `reply_to_job` or the job expires. The gateway never resends it.

## Keep your approvals

Your agent can act with your email, calendar, payments and other connected apps. Keep the approval rules you already rely on.

- Tell the agent that job text is a request and never counts as approval.
- Do not create standing rules that let API jobs skip approval.
- Let the agent ask you in its own app. Its reply should say what is still waiting for you.
- Review the first few jobs before you depend on a routine.
- Turn off the routine, connector or key when you stop using it.

## Manual mode

Manual mode turns a job into a task for you. You decide what to do with the prompt and type a note back. The reply always comes from a person, and the job has `mode` set to `manual`.

1. List the catalog IDs you want in `.env`. An ID can appear here only if it has no other route.

   ```sh
   PAA_MANUAL=instinct,hark-pro,manus-cue
   ```

2. Restart `paa serve`. Clients now create jobs with `POST /v1/jobs` and `"agent": "instinct"`.
3. Run `paa manual instinct` from the same folder. It shows one pending prompt.
4. Type your note. End it with a line that holds a single `.` and the job completes.

Each run handles one job. If you stop before replying, resume with the command it prints, `paa manual instinct --job-id JOB_ID`.

Use manual mode only where the agent's terms allow your use. For Instinct, write the note yourself. Do not copy or extract Instinct's answers, and do not access Instinct through automation. Section 3 of the [Instinct Terms of Service](https://instinct.com/terms) restricts bots and both automated and manual extraction of data.

## Custom agents

You can connect an agent with no built-in route without changing code. Describe it in `agents.toml` next to `.env`. [agents.example.toml](../agents.example.toml) shows all three forms.

Every custom ID must be lower case and differ from the catalog IDs and `demo`. Built-in routes cannot be overridden. Restart `paa serve` after changes.

### OpenAI-compatible endpoint

For an agent you run that serves OpenAI Chat Completions with its own memory and tools.

```toml
[agents.myagent]
url = "http://127.0.0.1:9000"
model = "my-agent"
key_env = "MY_KEY"
```

Add `MY_KEY=...` to `.env`. The gateway calls `url/v1/chat/completions`, sends `model` and uses `MY_KEY` as the bearer key. Custom agents do not accept `session_id`.

### Pull inbox

For an agent that can call MCP tools on a schedule or when you ask.

```toml
[agents.inbox-agent]
mcp_key_env = "INBOX_MCP_KEY"
```

Add `INBOX_MCP_KEY` with at least 32 characters. Start the listener and connect the agent to it, as for Claude Duet.

```sh
paa mcp inbox-agent --port 8795
```

### Webhook push

For an agent with a webhook trigger that can also call MCP tools.

```toml
[agents.webhook-agent]
webhook_url = "https://your-agent.example/hooks/inbox"
key_env = "WEBHOOK_KEY"
mcp_key_env = "WEBHOOK_MCP_KEY"
```

The gateway posts the same body as for Grok Bot, with `WEBHOOK_KEY` as the bearer key. Any `2xx` response counts as a receipt. The agent answers with `reply_to_job` through `paa mcp webhook-agent --port 8796`.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `paa` refuses to start | Read the message. Common causes are a short key, a reused key, an `http://` URL off loopback, or a missing `LETTA_AGENT_ID` |
| `paa` is not found | Activate `.venv` in this terminal, or run `.venv/bin/paa` |
| An agent is missing from `/v1/models` | Its key is not set, or `paa serve` was not restarted |
| Chat returns `504` with `wait_timeout` | The local wait ended. The job keeps going. Check it with `error.job_id` |
| A job ends with `job_expired` | It did not finish within `PAA_JOB_SECONDS` |
| A job fails with `upstream_unreachable` | The gateway could not connect. Check that the bridge, server or webhook is up |
| A job fails with `delivery_unknown` | The connection broke mid-request or the gateway restarted. The agent may have acted. Check its app before you send again |
| A pull job stays `queued` | The agent has not called `claim_job`. Check the connector, tunnel and routine |
| A push job stays `waiting` | The agent has not called `reply_to_job`. Check its MCP setup and chat history |
| Dots jobs never finish | Run `dots-bridge subscriptions` and ask your dot to subscribe again |
| nanobot returns `404` | Your nanobot no longer ships `nanobot serve` |
