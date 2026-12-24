"""Loopback control API. Connector listeners run separately."""

import asyncio
import json
import re
import secrets
from contextlib import asynccontextmanager

import httpx
from filelock import FileLock
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .config import CATALOG, SESSION_AGENTS, SETUPS, Settings
from .store import TERMINAL, Conflict, Store, public
from .worker import Worker


def error(status, code, message, **details):
    kind = "invalid_request_error" if status < 500 else "api_error"
    return JSONResponse(
        {"error": {"message": message, "type": kind, "code": code, **details}},
        status_code=status,
    )


async def read_body(request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise ValueError("Use Content-Type application/json.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 256000:
            raise ValueError("Body exceeds 256000 bytes.")
        body.extend(chunk)
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        raise ValueError("Invalid JSON.") from None
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object.")
    return parsed


def parse(data: dict, chat: bool):
    if chat:
        if (
            set(data) - {"model", "messages", "stream", "session_id"}
            or data.get("stream", False) is not False
        ):
            raise ValueError("Only model, messages, session_id and stream=false are supported.")
        messages = data.get("messages")
        if (
            not isinstance(messages, list)
            or len(messages) != 1
            or not isinstance(messages[0], dict)
            or messages[0].get("role") != "user"
            or set(messages[0]) != {"role", "content"}
        ):
            raise ValueError("Provide a single user message. The agent manages its own history.")
        agent, prompt = data.get("model"), messages[0]["content"]
    else:
        if set(data) - {"agent", "prompt", "session_id"}:
            raise ValueError("Only agent, prompt and session_id are supported.")
        agent, prompt = data.get("agent"), data.get("prompt")
    if not isinstance(agent, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", agent):
        raise ValueError("Specify a valid agent ID.")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 16000:
        raise ValueError("Use nonempty text up to 16000 characters.")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in prompt):
        raise ValueError("Expected valid Unicode.")
    sid = data.get("session_id")
    if sid is not None and (
        not isinstance(sid, str) or not re.fullmatch("[A-Za-z0-9-]{1,64}", sid)
    ):
        raise ValueError("session_id must be 1–64 ASCII letters, digits or hyphens.")
    return agent, prompt, sid


async def completion(worker, job):
    clock = asyncio.get_running_loop()
    until = clock.time() + worker.config.wait_seconds
    job_id = job["id"]
    while job["status"] not in TERMINAL:
        if clock.time() >= until:
            return error(504, "wait_timeout", "Check the job before resubmitting.", job_id=job_id)
        await asyncio.sleep(0.1)
        job = worker.store.get(job_id)
        if not job:
            return error(410, "gone", "The job is no longer stored.", job_id=job_id)
    if job["status"] != "completed":
        return error(
            504 if job["status"] == "expired" else 502,
            job["error"],
            "No final reply. Check the agent before retrying.",
            job_id=job_id,
        )
    return JSONResponse(
        {
            "id": "chatcmpl-" + job_id,
            "object": "chat.completion",
            "created": int(job["created_at"]),
            "model": job["agent"],
            "job_id": job_id,
            "mode": job["mode"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": job["reply"]},
                    "finish_reason": "stop",
                }
            ],
        }
    )


def create_app(settings: Settings, *, transport=None) -> Starlette:
    async def strip_cookies(request):
        # Sibling services on localhost share a cookie domain even on different ports.
        request.headers.pop("cookie", None)

    @asynccontextmanager
    async def lifespan(app):
        store = Store(settings.db)
        lock = FileLock(str(settings.db) + ".lock", timeout=0)
        try:
            # Recovery must never mark a second instance's active work interrupted.
            lock.acquire()
            async with httpx.AsyncClient(
                transport=transport,
                trust_env=False,
                event_hooks={"request": [strip_cookies]},
                follow_redirects=False,
                timeout=httpx.Timeout(settings.job_seconds, connect=10),
            ) as client:
                worker = Worker(settings, store, client)
                app.state.worker = worker
                worker.start()
                try:
                    yield
                finally:
                    await worker.close()
        finally:
            store.close()
            lock.release()

    async def health(request):
        return JSONResponse({"status": "ok"})

    async def models(request):
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {
                        "object": "model",
                        "id": name,
                        "owned_by": "local",
                        "created": 0,
                        "mode": route.mode,
                    }
                    for name, route in sorted(settings.routes.items())
                ],
            }
        )

    async def agents(request):
        return JSONResponse(
            {"source": CATALOG["source"], "as_of": CATALOG["as_of"], "data": settings.agents()}
        )

    async def fetch(request):
        job = request.app.state.worker.store.get(request.path_params["job_id"])
        if not job:
            return error(404, "job_not_found", "Unknown job.")
        return JSONResponse(public(job))

    async def submit(request: Request):
        chat = request.scope["path"] == "/v1/chat/completions"
        worker = request.app.state.worker
        try:
            agent, prompt, sid = parse(await read_body(request), chat)
            route = settings.routes.get(agent)
            if not route:
                if agent in SETUPS:
                    return error(409, "not_configured", "Agent is not configured. See /v1/agents.")
                return error(404, "unknown_agent", "Unknown agent. See /v1/agents.")
            if sid is not None and (agent not in SESSION_AGENTS or route.mode != "direct"):
                raise ValueError("session_id is unavailable for this route.")
            idem = request.headers.get("idempotency-key")
            if idem is not None and not re.fullmatch("[!-~]{1,128}", idem):
                raise ValueError(
                    "Idempotency-Key must be 1–128 printable ASCII characters without spaces."
                )
            job = worker.submit(agent, prompt, sid, idem)
        except ValueError as exc:
            return error(400, "invalid_request", str(exc))
        except Conflict as exc:
            return error(409, "idempotency_conflict", str(exc))
        if chat:
            return await completion(worker, job)
        return JSONResponse(
            public(job), status_code=202, headers={"Location": "/v1/jobs/" + job["id"]}
        )

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/health", health),
            Route("/v1/models", models),
            Route("/v1/agents", agents),
            Route("/v1/jobs", submit, methods=["POST"]),
            Route("/v1/jobs/{job_id}", fetch),
            Route("/v1/chat/completions", submit, methods=["POST"]),
        ],
    )

    async def authorize(request, call_next):
        expected = f"Bearer {settings.api_key}".encode()
        if request.scope["path"] != "/health" and not secrets.compare_digest(
            request.headers.get("authorization", "").encode(), expected
        ):
            return error(401, "unauthorized", "A valid gateway bearer key is required.")
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=authorize)
    return app
