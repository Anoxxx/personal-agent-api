"""Provider transports. Only final answers are returned as text."""

import asyncio
import re

import httpx

from .config import Route
from .store import Store


class UpstreamError(Exception):
    """Public code only. Never attach upstream bodies, URLs or credentials."""


def check_status(response: httpx.Response):
    if not response.is_success:
        raise UpstreamError(f"upstream_http_{response.status_code}")


def payload(response: httpx.Response) -> dict:
    check_status(response)
    body = response.json()
    if not isinstance(body, dict):
        raise UpstreamError("invalid_response")
    return body


async def dots(client, route: Route, job, store: Store, headers):
    url = route.url + "/api/messages"
    data = {"text": job["prompt"], "channel": route.channel, "idempotency_key": job["id"]}
    if route.subscription_id:
        data["subscription_id"] = route.subscription_id
    message = payload(await client.post(url, json=data, headers=headers))
    request_id = message["request_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", request_id):
        raise UpstreamError("invalid_response")
    store.record_upstream(job["id"], request_id)
    while True:
        if message["request_id"] != request_id:
            raise UpstreamError("mismatched_reply")
        state = message["reply_status"]
        if state == "replied":
            return message["reply"]
        if state in ("cancelled", "expired"):
            raise UpstreamError("upstream_" + state)
        if message["delivery_status"] in ("failed", "cancelled"):
            raise UpstreamError("delivery_failed")
        if state != "pending":
            raise UpstreamError("invalid_response")
        await asyncio.sleep(1)
        message = payload(await client.get(f"{url}/{request_id}", headers=headers))


async def dispatch(client: httpx.AsyncClient, route: Route, job: dict, store: Store) -> str | None:
    name = job["agent"]
    if route.mode == "demo":
        return "Echo: " + job["prompt"]
    headers = {"Authorization": "Bearer " + route.key}
    if route.mode == "push":
        # The connector gets a dedicated key at setup. Never send it in a prompt.
        data = {
            "job_id": job["id"],
            "message": job["prompt"],
            "instructions": (
                "Respond using reply_to_job with this exact job_id and your final answer as reply. "
                "Respect the account owner's approval rules. Ask for clarification if needed."
            ),
        }
        response = await client.post(route.url, headers=headers, json=data)
        check_status(response)
        if name == "poke" and payload(response).get("success") is not True:
            raise UpstreamError("delivery_failed")
        if name == "grok-bot" and response.status_code != 200:
            raise UpstreamError("unexpected_ack")
        return None
    if name == "dots":
        return await dots(client, route, job, store, headers)

    if name == "zeroclaw":
        if job["session_id"]:
            headers["X-Session-Id"] = job["session_id"]
        if route.webhook_secret:
            headers["X-Webhook-Secret"] = route.webhook_secret
        response = await client.post(
            route.url + "/webhook",
            params={"agent": route.model} if route.model else None,
            headers=headers,
            json={"message": job["prompt"]},
        )
        return payload(response)["response"]

    body = {"messages": [{"role": "user", "content": job["prompt"]}]}
    if name == "letta":
        result = payload(await client.post(route.url, json=body, headers=headers))
        replies = [
            msg["content"]
            for msg in result["messages"]
            if msg["message_type"] == "assistant_message"
        ]
        return "\n".join(replies)

    # Legacy nanobot serve chooses its configured model. Its API was removed in
    # HKUDS/nanobot@220d5e6 so this route is only for installations still serving it.
    if name != "nanobot":
        body["model"] = route.model
    if sid := job["session_id"]:
        if name == "hermes":
            headers["X-Hermes-Session-Id"] = sid
        elif name == "openclaw":
            body["user"] = sid
        else:
            body["session_id"] = sid
    url = route.url + "/v1/chat/completions"
    result = payload(await client.post(url, json=body, headers=headers))
    if name == "muse" and (result.get("muse_proxy") or {}).get("kind") == "cancel":
        raise UpstreamError("upstream_cancelled")
    choice = result["choices"][0]
    if choice.get("finish_reason") not in ("stop", None):
        raise UpstreamError("incomplete_reply")
    message = choice["message"]
    if message.get("role") != "assistant" or message.get("tool_calls"):
        raise UpstreamError("invalid_response")
    return message["content"]
