import asyncio
import json
from pathlib import Path

import httpx
import pytest
from conftest import CHAT, chat

from personal_agent_api.config import settings_from
from personal_agent_api.store import Store


def success(text="ok"):
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
            ]
        },
    )


@pytest.mark.parametrize(
    ("agent", "env_key", "model", "sid_field"),
    [
        ("muse", "MUSE_PROXY_API_KEY", "muse", "session_id"),
        ("openclaw", "OPENCLAW_GATEWAY_TOKEN", "openclaw/work", "user"),
        ("hermes", "HERMES_API_KEY", "hermes-agent", None),
        ("nanobot", "NANOBOT_API_KEY", None, "session_id"),
    ],
)
async def test_upstream_conversations(serve, env, agent, env_key, model, sid_field):
    env[env_key] = "upstream-only"
    env["OPENCLAW_AGENT"] = "work"
    requests = []

    def receive(req):
        requests.append(req)
        return success()

    async with serve(receive) as api:
        response = await api.post(CHAT, json=chat(agent, "next turn", session_id="repeat-1"))
        assert response.status_code == 200
        assert response.json()["choices"][0]["message"]["content"] == "ok"
        assert "upstream-only" not in (await api.get("/v1/agents")).text
    (req,) = requests
    assert req.headers["authorization"] == "Bearer upstream-only"
    assert req.url.path == "/v1/chat/completions"
    data = json.loads(req.content)
    assert data.get("model") == model
    assert data["messages"] == [{"role": "user", "content": "next turn"}]
    if sid_field:
        assert data[sid_field] == "repeat-1"
    else:
        assert req.headers["X-Hermes-Session-Id"] == "repeat-1"


async def test_letta_only_returns_assistant_messages(serve, env):
    env.update(LETTA_API_KEY="private", LETTA_AGENT_ID="agent-abc")

    def receive(req):
        assert str(req.url) == "https://api.letta.com/v1/agents/agent-abc/messages"
        assert json.loads(req.content) == {"messages": chat("letta")["messages"]}
        return httpx.Response(
            200,
            json={
                "messages": [
                    {"message_type": "assistant_message", "content": "A"},
                    {"message_type": "tool_return_message", "content": "private"},
                    {"message_type": "assistant_message", "content": "B"},
                ]
            },
        )

    async with serve(receive) as api:
        res = await api.post(CHAT, json=chat("letta"))
        assert res.json()["choices"][0]["message"]["content"] == "A\nB"


async def test_dots_accepted_is_not_a_reply(serve, env):
    env.update(DOTS_BRIDGE_API_KEY="test", DOTS_CHANNEL="mine", DOTS_SUBSCRIPTION_ID="sub_test")
    seen = []

    def receive(req):
        seen.append(req)
        if req.method == "POST":
            return httpx.Response(
                202,
                json={
                    "request_id": "req_1",
                    "delivery_status": "accepted",
                    "reply_status": "pending",
                    "reply": "ignore",
                },
            )
        return httpx.Response(
            200, json={"request_id": "req_1", "reply_status": "replied", "reply": "final"}
        )

    async with serve(receive) as api:
        res = await api.post(CHAT, json=chat("dots"))
        assert res.json()["choices"][0]["message"]["content"] == "final"
        assert [r.url.path for r in seen] == ["/api/messages", "/api/messages/req_1"]
        assert json.loads(seen[0].content) == {
            "idempotency_key": res.json()["job_id"],
            "channel": "mine",
            "subscription_id": "sub_test",
            "text": "Hello",
        }


@pytest.mark.parametrize(
    ("agent", "response", "error"),
    [
        (
            "dots",
            httpx.Response(200, json={"request_id": "abc", "reply_status": "cancelled"}),
            "upstream_cancelled",
        ),
        (
            "dots",
            httpx.Response(
                200,
                json={"request_id": "abc", "reply_status": "pending", "delivery_status": "failed"},
            ),
            "delivery_failed",
        ),
        (
            "muse",
            httpx.Response(200, json={"muse_proxy": {"kind": "cancel"}}),
            "upstream_cancelled",
        ),
        ("muse", httpx.Response(200, text="PRIVATE"), "invalid_response"),
        ("muse", httpx.Response(403, text="PRIVATE"), "upstream_http_403"),
        (
            "muse",
            httpx.Response(302, headers={"location": "https://example.com/PRIVATE"}),
            "upstream_http_302",
        ),
        ("muse", success("  "), "invalid_response"),
        ("muse", None, "delivery_unknown"),
    ],
)
async def test_errors_do_not_leak_or_retry(serve, env, agent, response, error):
    env.update(MUSE_PROXY_API_KEY="PRIVATE", DOTS_BRIDGE_API_KEY="a")
    calls = []

    def receive(req):
        calls.append(req)
        if response is None:
            raise httpx.ReadError("PRIVATE")
        return response

    async with serve(receive) as api:
        res = await api.post(CHAT, json=chat(agent))
        assert res.status_code == 502
        assert res.json()["error"]["code"] == error
        assert "PRIVATE" not in res.text and len(calls) == 1


@pytest.mark.parametrize("agent", ["poke", "grok-bot"])
async def test_push_waits_for_correlated_result(serve, env, agent):
    env.update(
        POKE_API_KEY="v2",
        POKE_MCP_KEY="p" * 32,
        GROK_BOT_WEBHOOK_URL="https://example.org/hook",
        GROK_BOT_WEBHOOK_KEY="webhook",
        GROK_BOT_MCP_KEY="g" * 32,
    )
    seen = []

    def receive(req):
        seen.append(req)
        return httpx.Response(200, json={"success": True, "message": "sent"})

    async with serve(receive) as api:
        res = await api.post("/v1/jobs", json={"agent": agent, "prompt": "hi"})
        await asyncio.sleep(0.05)
        (req,) = seen
        assert str(req.url) == (
            "https://poke.com/api/v1/inbound/api-message"
            if agent == "poke"
            else "https://example.org/hook"
        )
        assert req.headers["Authorization"] == (
            "Bearer v2" if agent == "poke" else "Bearer webhook"
        )
        data = json.loads(req.content)
        assert data["job_id"] == res.json()["id"] and data["message"] == "hi"
        assert set(data) == {"job_id", "message", "instructions"}
        status = (await api.get(res.headers["location"])).json()
        assert status["status"] == "waiting" and status["reply"] is None
        connector = Store(Path(env["PAA_DB"]))
        connector.answer(data["job_id"], agent, "push", "real answer")
        connector.close()
        assert (await api.get(res.headers["location"])).json()["reply"] == "real answer"


async def test_custom_route(tmp_path, env, serve):
    config = tmp_path / "agents.toml"
    config.write_text(
        '[agents.myagent]\nurl="https://agent.example"\nkey_env="TOKEN"\nmodel="main"'
    )
    env["TOKEN"] = "local"
    seen = []

    def receive(req):
        seen.append(req)
        return success("agent answer")

    async with serve(receive, settings_from(env, config)) as api:
        assert (await api.post(CHAT, json=chat("myagent"))).status_code == 200
    (req,) = seen
    assert str(req.url) == "https://agent.example/v1/chat/completions"
    assert json.loads(req.content) == chat("main")
    config.write_text(config.read_text().replace("myagent", "instinct"))
    with pytest.raises(ValueError):
        settings_from(env, config)


async def test_cookie_isolation(serve, env):
    env.update(HERMES_API_KEY="hermes", MUSE_PROXY_API_KEY="muse")
    cookies = []

    def receive(req):
        cookies.append(req.headers.get("Cookie"))
        response = success()
        response.headers["Set-Cookie"] = "session=example; Path=/"
        return response

    async with serve(receive) as client:
        for name in ("muse", "hermes"):
            assert (await client.post(CHAT, json=chat(name))).status_code == 200
    assert cookies == [None, None]


async def test_custom_connector_routes_and_early_callback(tmp_path, env, serve):
    config = tmp_path / "agents.toml"
    config.write_text("""
[agents.inbox-agent]
mcp_key_env = "INBOX_KEY"
[agents.webhook-agent]
mcp_key_env = "LISTENER_KEY"
webhook_url = "https://example.org/submit"
key_env = "SENDER_KEY"
""")
    env.update(INBOX_KEY="i" * 32, LISTENER_KEY="m" * 32, SENDER_KEY="send")
    settings = settings_from(env, config)
    connector = Store(settings.db)
    seen = []

    def receive(req):
        seen.append(req)
        job = json.loads(req.content)
        connector.answer(job["job_id"], "webhook-agent", "push", "callback")
        return httpx.Response(202)

    async with serve(receive, settings) as client:
        res = await client.post("/v1/jobs", json={"agent": "inbox-agent", "prompt": "claim me"})
        assert res.json()["status"] == "queued"
        assert connector.claim("inbox-agent", "pull")["prompt"] == "claim me"
        early = await client.post(CHAT, json=chat("webhook-agent"))
        assert early.json()["choices"][0]["message"]["content"] == "callback"
        assert len(seen) == 1 and seen[0].headers["Authorization"] == "Bearer send"
    connector.close()


async def test_disconnected_push_can_still_receive_reply(serve, env):
    env.update(POKE_API_KEY="v2", POKE_MCP_KEY="p" * 32)

    def receive(req):
        raise httpx.ReadTimeout("lost ack")

    async with serve(receive) as client:
        result = await client.post("/v1/jobs", json={"agent": "poke", "prompt": "test"})
        await asyncio.sleep(0.05)
        status = await client.get(result.headers["location"])
        assert status.json()["status"] == "waiting"


async def test_no_dispatch_when_unreachable(serve, env):
    env.update(POKE_API_KEY="v2", POKE_MCP_KEY="p" * 32)

    def receive(req):
        raise httpx.ConnectError("offline")

    async with serve(receive) as client:
        res = await client.post(CHAT, json=chat("poke"))
        assert res.json()["error"]["code"] == "upstream_unreachable"


async def test_zeroclaw_gateway(serve, env):
    env.update(ZEROCLAW_TOKEN="paired-token", ZEROCLAW_AGENT="web", ZEROCLAW_WEBHOOK_SECRET="hook")
    requests = []

    def receive(req):
        requests.append(req)
        return httpx.Response(200, json={"response": "ZeroClaw reply", "model": "ignored"})

    async with serve(receive) as api:
        result = await api.post(CHAT, json=chat("zeroclaw", "ask", session_id="thread"))
        assert result.json()["choices"][0]["message"]["content"] == "ZeroClaw reply"
    (req,) = requests
    assert str(req.url) == "http://127.0.0.1:42617/webhook?agent=web"
    assert req.headers["Authorization"] == "Bearer paired-token"
    assert req.headers["X-Session-Id"] == "thread"
    assert req.headers["X-Webhook-Secret"] == "hook"
    assert json.loads(req.content) == {"message": "ask"}
