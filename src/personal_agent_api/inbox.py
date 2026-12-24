"""Expose a single agent's inbox to its remote MCP connector."""

import secrets

from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken, TokenVerifier

from .config import Route
from .store import Conflict, Store


def create_inbox(agent: str, route: Route, store: Store):
    if route.mode not in ("pull", "push") or not route.mcp_key:
        raise ValueError("Configure an MCP route for this agent first.")

    class AgentKey(TokenVerifier):
        async def verify_token(self, token: str) -> AccessToken | None:
            if secrets.compare_digest(token.encode(), route.mcp_key.encode()):
                return AccessToken(token=token, client_id=agent, scopes=[])
            return None

    mcp = FastMCP(f"Personal Agent API ({agent})", auth=AgentKey(), mask_error_details=True)

    if route.mode == "pull":

        @mcp.tool
        async def claim_job() -> dict:
            """Take one pending request. Respect owner approvals. Reply with reply_to_job."""
            return store.claim(agent, route.mode) or {"empty": True}

    @mcp.tool
    async def reply_to_job(job_id: str, reply: str) -> dict:
        """Return your final text for the exact job_id you received. Never send credentials."""
        try:
            store.answer(job_id, agent, route.mode, reply)
        except (Conflict, ValueError):
            return {"accepted": False, "reason": "Invalid reply or unavailable job."}
        return {"accepted": True}

    return mcp.http_app(
        path="/mcp", stateless_http=True, json_response=True, max_request_body_size=2_000_000
    )
