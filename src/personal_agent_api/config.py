"""Only the operator chooses where credentials and prompts go."""

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
SETUPS = CATALOG["setups"]
PULL = ("duet", "town", "gemini-spark")
PUSH = ("poke", "grok-bot")
SESSION_AGENTS = {"muse", "hermes", "openclaw", "nanobot", "zeroclaw"}
# (credential variable, default origin, chat model if applicable)
DIRECT = {
    "dots": ("DOTS_BRIDGE_API_KEY", "http://127.0.0.1:8765", ""),
    "muse": ("MUSE_PROXY_API_KEY", "http://127.0.0.1:8766", "muse"),
    "openclaw": ("OPENCLAW_GATEWAY_TOKEN", "http://127.0.0.1:18789", "openclaw/default"),
    "hermes": ("HERMES_API_KEY", "http://127.0.0.1:8642", "hermes-agent"),
    "nanobot": ("NANOBOT_API_KEY", "http://127.0.0.1:8900", "nanobot"),
    "zeroclaw": ("ZEROCLAW_TOKEN", "http://127.0.0.1:42617", ""),
    "letta": ("LETTA_API_KEY", "https://api.letta.com", ""),
}


@dataclass(frozen=True)
class Route:
    mode: str
    url: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    model: str = ""
    mcp_key: str = field(default="", repr=False)
    channel: str = "default"
    subscription_id: str = ""
    webhook_secret: str = field(default="", repr=False)


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)
    routes: dict[str, Route]
    db: Path
    wait_seconds: int = 180
    job_seconds: int = 3600
    retention_seconds: int = 86400

    def agents(self) -> list[dict]:
        result = []
        for name in sorted(SETUPS.keys() | self.routes.keys()):
            route = self.routes.get(name)
            mode = route.mode if route else None
            if name in DIRECT:
                available = "direct"
            elif name in PULL:
                available = "pull"
            elif name in PUSH:
                available = "push"
            elif name in SETUPS:
                available = "manual"
            else:
                available = mode
            result.append(
                {
                    "id": name,
                    "setups": SETUPS.get(name, []),
                    "available_mode": available,
                    "configured": route is not None,
                    "mode": mode,
                    "session_id": name in SESSION_AGENTS and mode == "direct",
                }
            )
        return result


def endpoint(value: str, *, webhook: bool = False) -> str:
    parts = urlsplit(value)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        not parts.hostname
        or parts.username is not None
        or parts.fragment
        or (parts.query and not webhook)
        or not (parts.scheme == "https" or (local and parts.scheme == "http"))
    ):
        raise ValueError("Use HTTPS or loopback HTTP without embedded credentials.")
    if any(c.isspace() for c in value) or parts.port == 0:
        raise ValueError("Invalid endpoint URL.")
    return value if webhook else value.rstrip("/")


def secret(value: str, name: str, minimum: int = 1) -> str:
    if len(value) < minimum or not re.fullmatch(r"[!-~]+", value):
        raise ValueError(
            f"Set {name} to at least {minimum} printable ASCII characters without spaces."
        )
    return value


def custom_route(entry, env: dict[str, str]) -> Route:
    if not isinstance(entry, dict) or not all(
        isinstance(v, str) and v.strip() for v in entry.values()
    ):
        raise ValueError("Expected a table of nonempty strings for each custom agent.")

    def key(field):
        var = entry[field]
        if not re.fullmatch("[A-Z_][A-Z_0-9]*", var):
            raise ValueError(f"Invalid variable name for {field}.")
        return secret(env.get(var, ""), var, 32 if field == "mcp_key_env" else 1)

    if set(entry) == {"url", "model", "key_env"}:
        return Route("direct", endpoint(entry["url"]), key("key_env"), entry["model"])
    if set(entry) == {"mcp_key_env"}:
        return Route("pull", mcp_key=key("mcp_key_env"))
    if set(entry) == {"webhook_url", "key_env", "mcp_key_env"}:
        return Route(
            "push",
            endpoint(entry["webhook_url"], webhook=True),
            key("key_env"),
            mcp_key=key("mcp_key_env"),
        )
    raise ValueError("Unknown custom route format. See agents.example.toml.")


def settings_from(env: dict[str, str], agents_file: Path | None = None) -> Settings:
    api_key = secret(env.get("PAA_API_KEY", ""), "PAA_API_KEY", 32)
    routes = {}
    if env.get("PAA_DEMO") == "1":
        routes["demo"] = Route("demo")

    for name, (key_name, origin, model) in DIRECT.items():
        key = env.get(key_name)
        if not key:
            continue
        prefix = {"dots": "DOTS_BRIDGE", "muse": "MUSE_PROXY"}.get(name, name.upper())
        url = endpoint(env.get(prefix + "_URL") or origin)
        if name == "openclaw":
            model = "openclaw/" + (env.get("OPENCLAW_AGENT") or "default")
        if name == "letta":
            agent_id = env.get("LETTA_AGENT_ID", "")
            if not re.fullmatch("[a-zA-Z0-9_-]+", agent_id):
                raise ValueError("Set LETTA_AGENT_ID to the ID of an existing agent.")
            url += f"/v1/agents/{agent_id}/messages"
        options = {}
        if name == "dots":
            options["channel"] = env.get("DOTS_CHANNEL") or "default"
            options["subscription_id"] = env.get("DOTS_SUBSCRIPTION_ID", "")
        if name == "zeroclaw":
            model = env.get("ZEROCLAW_AGENT", "")
            if hook_secret := env.get("ZEROCLAW_WEBHOOK_SECRET"):
                options["webhook_secret"] = secret(hook_secret, "ZEROCLAW_WEBHOOK_SECRET")
        routes[name] = Route("direct", url, secret(key, key_name), model, **options)

    for name in PULL + PUSH:
        var = name.upper().replace("-", "_") + "_MCP_KEY"
        if name == "poke":
            key_var = "POKE_API_KEY"
            url = "https://poke.com/api/v1/inbound/api-message"
        elif name == "grok-bot":
            key_var = "GROK_BOT_WEBHOOK_KEY"
            url = env.get("GROK_BOT_WEBHOOK_URL", "")
        else:
            key_var = url = ""
        if not env.get(var) and not env.get(key_var):
            continue
        token = secret(env.get(var, ""), var, 32)
        if name in PULL:
            routes[name] = Route("pull", mcp_key=token)
        else:
            if not url:
                raise ValueError("Set GROK_BOT_WEBHOOK_URL to your routine webhook.")
            routes[name] = Route(
                "push",
                endpoint(url, webhook=True),
                secret(env.get(key_var, ""), key_var),
                mcp_key=token,
            )

    for name in env.get("PAA_MANUAL", "").split(","):
        name = name.strip()
        if not name:
            continue
        if name not in SETUPS or name in routes:
            raise ValueError("PAA_MANUAL requires catalog IDs without another configured route.")
        routes[name] = Route("manual")

    if agents_file and agents_file.is_file():
        with agents_file.open("rb") as f:
            document = tomllib.load(f)
        if set(document) != {"agents"} or not isinstance(document["agents"], dict):
            raise ValueError("Use [agents.name] sections in agents.toml.")
        for name, entry in document["agents"].items():
            if not re.fullmatch("[a-z][a-z0-9_-]{0,63}", name) or name in SETUPS or name == "demo":
                raise ValueError("Use a distinct lower-case custom agent ID.")
            routes[name] = custom_route(entry, env)

    local_keys = [api_key, *(r.mcp_key for r in routes.values() if r.mcp_key)]
    if len(set(local_keys)) != len(local_keys) or any(
        r.key in local_keys or r.webhook_secret in local_keys for r in routes.values()
    ):
        raise ValueError("Use independent keys for the gateway, each MCP listener and upstreams.")

    def seconds(var, default):
        s = env.get(var) or str(default)
        if not re.fullmatch("[0-9]{1,9}", s) or int(s) < 1:
            raise ValueError(f"{var} must be a positive number of seconds.")
        return int(s)

    return Settings(
        api_key,
        routes,
        Path(env.get("PAA_DB") or ".paa/jobs.sqlite3").expanduser(),
        seconds("PAA_WAIT_SECONDS", 180),
        seconds("PAA_JOB_SECONDS", 3600),
        seconds("PAA_RETENTION_SECONDS", 86400),
    )


def load_settings() -> Settings:
    env = {k: v for k, v in dotenv_values(".env", interpolate=False).items() if v is not None}
    return settings_from({**env, **os.environ}, Path("agents.toml"))
