"""Local operator commands."""

import argparse
import asyncio
import os
import secrets
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn

from .api import create_app
from .config import load_settings, settings_from
from .store import Conflict, Store


def init():
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    with os.fdopen(os.open(".env", flags, 0o600), "w", encoding="utf-8") as f:
        f.write(f"PAA_API_KEY={secrets.token_urlsafe(32)}\nPAA_DEMO=1\n")
    print("Created .env with a private key. Start the demo with paa serve.")


def turn(agent, prompt):
    return {"model": agent, "messages": [{"role": "user", "content": prompt}]}


async def check_demo(client, key):
    if (await client.get("/v1/models")).status_code != 401:
        raise ValueError("Demo failed. Expected HTTP 401 without a key.")
    client.headers["Authorization"] = "Bearer " + key
    models = (await client.get("/v1/models")).raise_for_status().json()
    if [model["id"] for model in models["data"]] != ["demo"]:
        raise ValueError("Demo failed. Expected only the demo route.")

    chat = await client.post("/v1/chat/completions", json=turn("demo", "hello"))
    result = chat.raise_for_status().json()
    reply = result["choices"][0]["message"]["content"]
    if reply != "Echo: hello":
        raise ValueError("Demo failed. Unexpected chat reply.")
    job = (await client.get("/v1/jobs/" + result["job_id"])).raise_for_status().json()
    if job["status"] != "completed" or job["reply"] != reply:
        raise ValueError("Demo failed. The saved job did not match the chat reply.")
    return reply


async def demo():
    # Keep the same socket from port allocation through shutdown. Only this process owns it.
    with (
        TemporaryDirectory(prefix="paa-demo-") as folder,
        socket.create_server(("127.0.0.1", 0)) as sock,
    ):
        config = settings_from(
            {
                "PAA_API_KEY": secrets.token_urlsafe(32),
                "PAA_DEMO": "1",
                "PAA_DB": str(Path(folder) / "jobs.sqlite3"),
                "PAA_WAIT_SECONDS": "5",
            }
        )
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(config),
                access_log=False,
                log_level="error",
                ws="none",
                workers=1,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=8) as client:
                reply = await check_demo(client, config.api_key)
        finally:
            server.should_exit = True
            await task
    print("Local demo passed. No agent account was contacted.")
    print("The gateway rejected a request without a key (HTTP 401).")
    print(f"Chat and the saved job both returned '{reply}'.")
    print("The temporary gateway stopped and its database was removed.")
    print("For a lasting setup, run 'paa init' in a new folder.")
    print("Review routes with 'paa doctor' before starting 'paa serve'.")


def ask(args, config):
    response = httpx.post(
        f"http://127.0.0.1:{args.port}/v1/chat/completions",
        headers={"Authorization": "Bearer " + config.api_key},
        json=turn(args.agent, args.prompt),
        timeout=config.wait_seconds + 10,
        trust_env=False,
    )
    if not response.is_success:
        print(response.text, file=sys.stderr)
        return 1
    print(response.json()["choices"][0]["message"]["content"])
    return 0


def manual(store, agent, job_id):
    if job_id:
        job = store.get(job_id)
        if (
            not job
            or job["agent"] != agent
            or job["mode"] != "manual"
            or job["status"] != "waiting"
        ):
            raise ValueError("No matching manual job awaiting a reply.")
        prompt = job["prompt"]
    else:
        item = store.claim(agent, "manual")
        if not item:
            print("No pending requests.")
            return
        job_id, prompt = item["job_id"], item["prompt"]
    print(f"Resume with paa manual {agent} --job-id {job_id}")
    safe_prompt = "".join(c if c.isprintable() or c in "\t\n" else repr(c)[1:-1] for c in prompt)
    print(f"Review this request and use {agent} yourself.\n\n{safe_prompt}\n")
    if agent == "instinct":
        print("Enter your own note for permitted use only. Do not copy or extract Instinct data.")
    else:
        print("Enter a reply you have permission to share.")
    print("Finish with a single dot on a line of its own.", flush=True)
    lines = []
    for line in sys.stdin:
        if line.rstrip("\r\n") == ".":
            break
        lines.append(line)
    store.answer(job_id, agent, "manual", "".join(lines).rstrip("\r\n"))
    print("Reply saved.")


def run(args):
    if args.command == "init":
        return init()
    if args.command == "demo":
        return asyncio.run(demo())
    config = load_settings()
    if args.command == "doctor":
        print("Local configuration only. No connectivity checks.")
        for entry in config.agents():
            if (
                entry["configured"]
                or entry["available_mode"] != "manual"
                or entry["id"] == "instinct"
            ):
                label = entry["mode"] or f"off ({entry['available_mode']})"
                print(f"{entry['id']:<20} {label}")
        return
    if args.command == "ask":
        return ask(args, config)
    if args.command == "serve":
        uvicorn.run(create_app(config), host="127.0.0.1", port=args.port, access_log=False)
        return
    route = config.routes.get(args.agent)
    if not route:
        raise ValueError("Agent is not configured. Check paa doctor.")
    store = Store(config.db)
    try:
        if args.command == "manual":
            if route.mode != "manual":
                raise ValueError("Agent is not configured for manual exchange.")
            return manual(store, args.agent, args.job_id)
        try:
            from .inbox import create_inbox
        except ImportError as exc:
            raise ValueError("Install the mcp extra first with pip install '.[mcp]'.") from exc
        app = create_inbox(args.agent, route, store)
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
    finally:
        store.close()


def parser():
    p = argparse.ArgumentParser(description="Call your own personal agents.")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Test a temporary local gateway without setup or an account")
    commands.add_parser("init", help="Create a private .env file")
    commands.add_parser("doctor", help="Show route configuration without sending any requests")
    serve = commands.add_parser("serve", help="Start the local gateway")
    send = commands.add_parser("ask", help="Send a single text turn to the gateway")
    send.add_argument("agent")
    send.add_argument("prompt")
    for sub in (serve, send):
        sub.add_argument("--port", type=int, default=8787)
    operator = commands.add_parser("manual", help="Take one manual job and enter its reply")
    operator.add_argument("agent")
    operator.add_argument("--job-id", help="Resume a claimed job")
    mcp = commands.add_parser("mcp", help="Start a separate MCP listener for one agent")
    mcp.add_argument("agent")
    mcp.add_argument("--port", type=int, default=8790)
    return p


def main():
    args = parser().parse_args()
    try:
        return run(args)
    except FileExistsError:
        raise SystemExit("File already exists. No changes made.") from None
    except (OSError, ValueError, Conflict, httpx.HTTPError) as exc:
        raise SystemExit(str(exc)) from None
