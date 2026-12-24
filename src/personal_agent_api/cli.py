"""Local operator commands."""

import argparse
import os
import secrets
import sys

import httpx
import uvicorn

from .api import create_app
from .config import load_settings
from .store import Conflict, Store


def init():
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    with os.fdopen(os.open(".env", flags, 0o600), "w", encoding="utf-8") as f:
        f.write(f"PAA_API_KEY={secrets.token_urlsafe(32)}\nPAA_DEMO=1\n")
    print("Created .env with a private key. Start the demo with paa serve.")


def ask(args, config):
    response = httpx.post(
        f"http://127.0.0.1:{args.port}/v1/chat/completions",
        headers={"Authorization": "Bearer " + config.api_key},
        json={"model": args.agent, "messages": [{"role": "user", "content": args.prompt}]},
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
