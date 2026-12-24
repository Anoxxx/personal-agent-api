"""Real sockets, separate processes, SDK clients and a temporary private database."""

import asyncio
import os
import secrets
import socket
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values
from fastmcp import Client
from openai import AsyncOpenAI

from personal_agent_api import cli

PAA = str(Path(sys.executable).parent / "paa")
LOCAL = "http://127.0.0.1"


async def launch(path, *args, **overrides):
    env = {
        k: v for k, v in os.environ.items() if k in ("HOME", "PATH", "LANG", "SYSTEMROOT", "TMPDIR")
    }
    env["PYTHONUTF8"] = "1"
    env.update(overrides)
    return await asyncio.create_subprocess_exec(
        PAA,
        *args,
        cwd=path,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )


@asynccontextmanager
async def server(path, *args):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = await launch(path, *args, "--port", str(port))
    url = f"{LOCAL}:{port}"
    try:
        async with httpx.AsyncClient(trust_env=False) as probe:
            async with asyncio.timeout(30):
                while True:
                    if process.returncode is not None:
                        raise AssertionError((await process.communicate())[1].decode())
                    try:
                        await probe.get(url + "/health")
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.05)
        yield url
    finally:
        if process.returncode is None:
            process.terminate()
        try:
            await asyncio.wait_for(process.communicate(), 5)
        except TimeoutError:
            process.kill()
            await process.communicate()


async def test_cli_openai_and_mcp_roundtrip(tmp_path):
    init = await launch(tmp_path, "init")
    assert await init.wait() == 0
    config = tmp_path / ".env"
    key = dotenv_values(config)["PAA_API_KEY"]
    assert key and len(key) >= 32
    assert await (await launch(tmp_path, "init")).wait() != 0
    assert dotenv_values(config)["PAA_API_KEY"] == key
    duet = secrets.token_urlsafe(32)
    with config.open("a") as f:
        f.write(f"DUET_MCP_KEY={duet}\nPAA_MANUAL=instinct\n")
    doctor = await launch(tmp_path, "doctor")
    report = (await doctor.communicate())[0].decode()
    assert "duet" in report and "manual" in report
    assert key not in report and duet not in report
    async with server(tmp_path, "serve") as url, server(tmp_path, "mcp", "duet") as mcp:
        async with AsyncOpenAI(api_key=key, base_url=url + "/v1", max_retries=0, timeout=10) as sdk:
            assert {m.id for m in (await sdk.models.list()).data} == {"demo", "duet", "instinct"}
            response = await sdk.chat.completions.create(
                model="demo",
                messages=[{"role": "user", "content": "ping"}],
            )
            assert response.choices[0].message.content == "Echo: ping"
        ask = await launch(tmp_path, "ask", "demo", "hello", "--port", url.rsplit(":", 1)[1])
        assert (await ask.communicate())[0].decode().strip() == "Echo: hello"
        assert ask.returncode == 0
        denied = await launch(
            tmp_path,
            "ask",
            "demo",
            "hello",
            "--port",
            url.rsplit(":", 1)[1],
            PAA_API_KEY=secrets.token_urlsafe(32),
        )
        out, err = await denied.communicate()
        assert denied.returncode == 1 and not out and b"unauthorized" in err
        async with httpx.AsyncClient(
            base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False
        ) as api:
            # Gateway and connector keys must never work on the other port.
            assert (await api.post(mcp + "/mcp", json={})).status_code == 401
            assert (
                await api.get("/v1/agents", headers={"Authorization": "Bearer " + duet})
            ).status_code == 401
            assert (await api.get(mcp + "/v1/models")).status_code == 404
            manual = (
                await api.post("/v1/jobs", json={"agent": "instinct", "prompt": "operator request"})
            ).json()
            job = (
                await api.post("/v1/jobs", json={"agent": "duet", "prompt": "private request"})
            ).json()
            async with Client(mcp + "/mcp", auth=duet) as connector:
                tools = await connector.list_tools()
                assert {t.name for t in tools} == {"reply_to_job", "claim_job"}
                claimed = (await connector.call_tool("claim_job", {})).data
                assert claimed["prompt"] == "private request" and claimed["job_id"] == job["id"]
                assert (await connector.call_tool("claim_job", {})).data == {"empty": True}
                for target, expected in ((manual, False), (job, True)):
                    result = await connector.call_tool(
                        "reply_to_job", {"job_id": target["id"], "reply": "Duet reply"}
                    )
                    assert result.data["accepted"] is expected
            saved = (await api.get("/v1/jobs/" + job["id"])).json()
            assert saved["reply"] == "Duet reply"
            operator = await launch(tmp_path, "manual", "instinct")
            out, err = await operator.communicate(b"manual response\nsecond line\n.\n")
            assert operator.returncode == 0, err
            assert b"operator request" in out and b"private request" not in out
            saved = (await api.get("/v1/jobs/" + manual["id"])).json()
            assert saved["reply"] == "manual response\nsecond line"


async def test_webhook_trigger_and_mcp_callback(tmp_path):
    import json

    received = asyncio.Queue()

    async def webhook(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        headers = dict(line.split(b": ", 1) for line in request.splitlines()[1:] if line)
        body = await reader.readexactly(int(headers[b"Content-Length"]))
        await received.put((headers, json.loads(body)))
        writer.write(b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    listener = await asyncio.start_server(webhook, "127.0.0.1", 0)
    async with listener:
        port = listener.sockets[0].getsockname()[1]
        assert await (await launch(tmp_path, "init")).wait() == 0
        config = tmp_path / ".env"
        key = dotenv_values(config)["PAA_API_KEY"]
        token = secrets.token_urlsafe(32)
        with config.open("a") as f:
            f.write(f"WEBHOOK_MCP_KEY={token}\nWEBHOOK_KEY=delivery\n")
        (tmp_path / "agents.toml").write_text(f"""
[agents.webhook-agent]
webhook_url = "http://127.0.0.1:{port}/submit"
key_env = "WEBHOOK_KEY"
mcp_key_env = "WEBHOOK_MCP_KEY"
""")
        async with (
            server(tmp_path, "serve") as url,
            server(tmp_path, "mcp", "webhook-agent") as mcp,
            httpx.AsyncClient(
                base_url=url, headers={"Authorization": "Bearer " + key}, trust_env=False
            ) as api,
            Client(mcp + "/mcp", auth=token) as connector,
        ):
            assert {tool.name for tool in await connector.list_tools()} == {"reply_to_job"}
            result = await api.post("/v1/jobs", json={"agent": "webhook-agent", "prompt": "check"})
            headers, body = await asyncio.wait_for(received.get(), 3)
            assert headers[b"Authorization"] == b"Bearer delivery"
            assert body["message"] == "check" and body["job_id"] == result.json()["id"]
            assert token not in str(body) and key not in str(body)
            assert (await api.get(result.headers["location"])).json()["reply"] is None
            reply = await connector.call_tool(
                "reply_to_job", {"job_id": body["job_id"], "reply": "confirmed"}
            )
            assert reply.data == {"accepted": True}
            assert (await api.get(result.headers["location"])).json()["reply"] == "confirmed"


async def test_one_command_demo_ignores_local_configuration(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    # Neither file should be opened, even in a folder with an existing deployment.
    (tmp_path / ".env").write_bytes(b"\xff")
    (tmp_path / "agents.toml").write_text("[broken")
    key = secrets.token_urlsafe(32)
    process = await launch(
        tmp_path,
        "demo",
        TMPDIR=str(scratch),
        PAA_API_KEY=key,
        PAA_DEMO="0",
        PAA_DB=str(tmp_path / "operator.sqlite3"),
        MUSE_PROXY_API_KEY=key,
        HTTP_PROXY="http://127.0.0.1:1",
        NO_PROXY="",
    )
    out, err = await asyncio.wait_for(process.communicate(), 15)
    assert process.returncode == 0, err
    assert b"401" in out and b"Echo: hello" in out and b"saved job" in out
    assert b"No agent account" in out and b"paa init" in out
    assert key.encode() not in out + err
    assert (tmp_path / ".env").read_bytes() == b"\xff"
    assert (tmp_path / "agents.toml").read_text() == "[broken"
    assert {p.name for p in tmp_path.iterdir()} == {".env", "agents.toml", "scratch"}
    assert not list(scratch.iterdir())


async def test_demo_stops_on_failed_auth_check(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    check = cli.check_demo
    endpoints = []

    async def already_authorized(client, key):
        endpoints.append((client.base_url.host, client.base_url.port))
        # Simulate a protected endpoint returning 200 during the anonymous probe.
        client.headers["Authorization"] = "Bearer " + key
        await check(client, key)

    monkeypatch.setattr(cli, "check_demo", already_authorized)
    with pytest.raises(ValueError, match="401"):
        await cli.demo()
    assert "passed" not in capsys.readouterr().out
    assert not list(tmp_path.iterdir())
    assert endpoints[0][0] == "127.0.0.1"
    with socket.create_server(endpoints[0]):
        pass
