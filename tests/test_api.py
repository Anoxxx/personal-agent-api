import asyncio
import os
import time
from pathlib import Path

import httpx
import pytest
from conftest import CHAT, chat

from personal_agent_api.config import settings_from
from personal_agent_api.store import Conflict, Store


async def test_catalog_is_not_a_list_of_enabled_endpoints(serve, env):
    async with serve() as api:
        api.headers.clear()
        assert (await api.get("/health")).json() == {"status": "ok"}
        for url in ["/v1/models", "/v1/jobs/foo", "/v1/agents"]:
            assert (await api.get(url)).status_code == 401
        assert (await api.post(CHAT, json=chat("demo"))).status_code == 401
        api.headers["Authorization"] = "Bearer " + env["PAA_API_KEY"]
        items = (await api.get("/v1/agents")).json()["data"]
        assert sum(len(x["setups"]) for x in items) == 42
        modes = {x["id"]: x["available_mode"] for x in items}
        assert modes["instinct"] == "manual"
        assert modes["duet"] == "pull"
        assert modes["dots"] == modes["muse"] == "direct"
        assert modes["grok-bot"] == "push"
        assert [m["id"] for m in (await api.get("/v1/models")).json()["data"]] == ["demo"]
        assert (await api.post(CHAT, json=chat("instinct"))).status_code == 409
        assert (await api.post(CHAT, json=chat("unknown"))).status_code == 404
        assert (await api.get("/v1/jobs/missing")).status_code == 404


async def test_invalid_inputs_never_dispatch(serve, env):
    env["MUSE_PROXY_API_KEY"] = "test"
    async with serve() as api:
        for data in [
            None,
            {},
            [],
            chat("muse", "  "),
            chat("muse", "x" * 16001),
            chat("demo", stream=True),
            chat("muse", tools=[]),
            chat("demo", session_id="not-supported"),
            chat("muse", session_id="bad\n"),
            chat("muse", [{"type": "image"}]),
            {"model": "demo", "messages": [{"role": "system", "content": "hello"}]},
            {"model": "demo", "messages": chat("demo")["messages"] * 2},
            {"model": ["demo"]},
            {"agent": "demo", "prompt": "hi"},
        ]:
            res = await api.post(CHAT, json=data)
            assert res.status_code == 400
            assert res.json()["error"]["code"] == "invalid_request"
        for raw in [
            b"{bad",
            b'{"a":"' + b"a" * 257000 + b'"}',
            b'{"model":"demo","messages":[{"role":"user","content":"\\udfff"}]}',
        ]:
            res = await api.post(CHAT, content=raw, headers={"content-type": "application/json"})
            assert res.status_code == 400
        assert (
            await api.post(
                "/v1/jobs", json={"agent": "demo", "prompt": "hi", "url": "https://invalid"}
            )
        ).status_code == 400


async def test_repeat_across_jobs_and_chat_and_restart(serve, env):
    key = {"Idempotency-Key": "task-1"}
    data = {"agent": "demo", "prompt": "Hello 🌏"}
    async with serve() as api:
        first = await api.post("/v1/jobs", json=data, headers=key)
        assert first.status_code == 202
        response = await api.post(CHAT, json=chat("demo", data["prompt"]), headers=key)
        assert response.status_code == 200
        assert response.json()["job_id"] == first.json()["id"]
        assert response.json()["choices"][0]["message"]["content"] == "Echo: Hello 🌏"
        assert (
            await api.post(CHAT, json=chat("demo", "different"), headers=key)
        ).status_code == 409
        assert "prompt" not in first.json()
    if os.name == "posix":
        assert (await asyncio.to_thread(Path(env["PAA_DB"]).stat)).st_mode & 0o077 == 0
    async with serve() as api:
        saved = (await api.get(first.headers["location"])).json()
        assert saved["reply"] == "Echo: Hello 🌏"
        assert (await api.post("/v1/jobs", json=data, headers=key)).json() == saved


async def test_duplicate_concurrent_posts_call_upstream_once(serve, env):
    env["MUSE_PROXY_API_KEY"] = "test-key"
    calls = []

    async def send(req):
        calls.append(req)
        await asyncio.sleep(0.15)
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "once"}}]}
        )

    async with serve(send) as api:
        responses = await asyncio.gather(
            *[
                api.post(CHAT, json=chat("muse"), headers={"Idempotency-Key": "same"})
                for _ in range(5)
            ]
        )
        assert all(r.status_code == 200 for r in responses)
        assert len({r.json()["id"] for r in responses}) == len(calls) == 1


async def test_wait_timeout_still_accepts_manual_reply(serve, env):
    env.update(PAA_MANUAL="instinct", PAA_WAIT_SECONDS="1", DUET_MCP_KEY="d" * 32)
    async with serve() as api:
        response = await api.post(CHAT, json=chat("instinct"))
        assert response.status_code == 504
        job_id = response.json()["error"]["job_id"]
        operator = Store(Path(env["PAA_DB"]))
        assert operator.claim("duet", "pull") is None
        assert operator.claim("instinct", "manual")["job_id"] == job_id
        assert operator.claim("instinct", "manual") is None
        with pytest.raises(Conflict):
            operator.answer(job_id, "duet", "pull", "wrong")
        operator.answer(job_id, "instinct", "manual", "actual reply")
        operator.answer(job_id, "instinct", "manual", "actual reply")
        with pytest.raises(Conflict):
            operator.answer(job_id, "instinct", "manual", "replacement")
        operator.close()
        result = (await api.get("/v1/jobs/" + job_id)).json()
        assert result["reply"] == "actual reply" and result["mode"] == "manual"


def test_expiry_restart_and_pruning(env, monkeypatch):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    store = Store(Path(env["PAA_DB"]))
    old, _ = store.submit("duet", "pull", "question", None, None, 5)
    waiting, _ = store.submit("duet", "pull", "question", None, None, 60)
    sending, _ = store.submit("muse", "direct", "question", None, None, 60)
    now += 10
    store.maintain(30, startup=True)
    assert store.get(old["id"])["status"] == "expired"
    assert store.get(sending["id"])["error"] == "delivery_unknown"
    assert store.claim("duet", "pull")["job_id"] == waiting["id"]
    with pytest.raises(Conflict):
        store.answer(old["id"], "duet", "pull", "late")
    now += 27
    store.maintain(30)
    assert store.get(old["id"]) is None
    assert store.get(waiting["id"])["status"] == "waiting"
    store.close()


@pytest.mark.parametrize(
    "extra",
    [
        {"PAA_API_KEY": "short"},
        {"DUET_MCP_KEY": "short"},
        {"DUET_MCP_KEY": "z" * 32, "TOWN_MCP_KEY": "z" * 32},
        {"PAA_MANUAL": "invalid"},
        {"PAA_MANUAL": "duet", "DUET_MCP_KEY": "d" * 32},
        {"POKE_MCP_KEY": "z" * 32},
        {"GROK_BOT_WEBHOOK_KEY": "a"},
        {"MUSE_PROXY_API_KEY": "token", "MUSE_PROXY_URL": "http://example.org/"},
        {"MUSE_PROXY_API_KEY": "token", "MUSE_PROXY_URL": "https://user:pass@example.org/"},
        {"LETTA_API_KEY": "token", "LETTA_AGENT_ID": "../other"},
    ],
)
def test_unsafe_config_fails(env, extra):
    with pytest.raises(ValueError):
        settings_from({**env, **extra})


async def test_second_gateway_cannot_interrupt_a_running_job(env, serve):
    from filelock import Timeout

    env["MUSE_PROXY_API_KEY"] = "test"
    hold = asyncio.Event()

    async def waiting(req):
        await hold.wait()
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
        )

    async with serve(waiting) as api:
        result = await api.post("/v1/jobs", json={"agent": "muse", "prompt": "test"})
        with pytest.raises(Timeout):
            async with serve():
                pytest.fail("Second gateway must not run recovery")
        assert (await api.get(result.headers["location"])).json()["status"] == "running"
        hold.set()
        await asyncio.sleep(0.05)
        assert (await api.get(result.headers["location"])).json()["reply"] == "ok"


def test_early_push_receipt_survives_restart_without_redispatch(env):
    store = Store(Path(env["PAA_DB"]))
    job, _ = store.submit("poke", "push", "hi", None, "resumable", 60)
    store.maintain(30, startup=True)
    assert store.get(job["id"])["status"] == "waiting"
    store.answer(job["id"], "poke", "push", "answer after restart")
    replay, new = store.submit("poke", "push", "hi", None, "resumable", 60)
    assert not new and replay["reply"] == "answer after restart"
    store.close()
