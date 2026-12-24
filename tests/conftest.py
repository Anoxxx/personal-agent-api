from contextlib import asynccontextmanager

import httpx
import pytest

from personal_agent_api.api import create_app
from personal_agent_api.config import settings_from


@pytest.fixture
def env(tmp_path):
    return {
        "PAA_API_KEY": "gateway-" + "a" * 32,
        "PAA_DEMO": "1",
        "PAA_DB": str(tmp_path / "private" / "test.sqlite3"),
        "PAA_WAIT_SECONDS": "3",
    }


@pytest.fixture
def serve(env):
    @asynccontextmanager
    async def gateway(handler=None, settings=None):
        config = settings or settings_from(env)
        transport = httpx.MockTransport(handler) if handler else None
        app = create_app(config, transport=transport)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://127.0.0.1",
                headers={"Authorization": "Bearer " + config.api_key},
            ) as client:
                yield client

    return gateway


def chat(name, prompt="Hello", **extra):
    return {"model": name, "messages": [{"role": "user", "content": prompt}], **extra}


CHAT = "/v1/chat/completions"
