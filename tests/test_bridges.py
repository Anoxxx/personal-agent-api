"""Optional upstream compatibility checks. Only the external assistant is simulated."""

import base64
import json
import secrets

import httpx
import pytest
from conftest import CHAT, chat

from personal_agent_api.api import create_app
from personal_agent_api.config import settings_from


async def call_gateway(env, upstream, name, **options):
    app = create_app(settings_from(env), transport=httpx.ASGITransport(app=upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + env["PAA_API_KEY"]},
        ) as api:
            result = await api.post(CHAT, json=chat(name, "Hello 🌏", **options))
            assert result.status_code == 200, result.text
            return result.json()["choices"][0]["message"]["content"]


async def test_muse_proxy_app(env, tmp_path):
    proxy = pytest.importorskip("muse_proxy.app")
    from muse_proxy.config import Settings

    class Device:
        async def stream_chat(self, text, session_id=None):
            assert session_id == "my-chat"
            yield "Muse received "
            yield text

    env["MUSE_PROXY_API_KEY"] = secrets.token_urlsafe(32)
    settings = Settings(api_key=env["MUSE_PROXY_API_KEY"], state_dir=tmp_path)
    app = proxy.create_app(settings, client=Device())
    async with app.router.lifespan_context(app):
        reply = await call_gateway(env, app, "muse", session_id="my-chat")
        assert reply == "Muse received Hello 🌏"


async def test_dots_bridge_app(env, tmp_path):
    dots = pytest.importorskip("dots_bridge")
    from cryptography.fernet import Fernet

    env["DOTS_BRIDGE_API_KEY"] = secrets.token_urlsafe(32)
    settings = dots.Settings(
        api_key=env["DOTS_BRIDGE_API_KEY"],
        owner_key=secrets.token_urlsafe(32),
        db_path=tmp_path / "dots.db",
        storage_key=Fernet.generate_key().decode(),
        worker_interval_seconds=0.03,
    )
    events = []

    async def receive(url, body, headers):
        event = json.loads(body)
        if event.get("type") == "verification":
            return httpx.Response(200, json={"challenge": event["challenge"]})
        data = event["data"]
        events.append(data)
        await bridge.reply_to_app(data["request_id"], "Dots received " + data["text"])
        return httpx.Response(202)

    bridge = dots.DotsBridge(settings, webhook_post=receive)
    app = dots.create_app(settings, bridge=bridge)
    async with app.router.lifespan_context(app):
        await bridge.subscribe(
            {
                "name": "app.message.created",
                "arguments": {"channel": "default"},
                "delivery": {
                    "mode": "webhook",
                    "url": "https://callback.example/events",
                    "secret": "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode(),
                },
            },
            settings.owner_user_id,
        )
        assert await call_gateway(env, app, "dots") == "Dots received Hello 🌏"
        assert len(events) == 1
