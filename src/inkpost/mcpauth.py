"""Bearer tokens for MCP over HTTP. OAuth is an extension point only."""

from __future__ import annotations

from mcp.server.auth.provider import AccessToken

from inkpost.vault import DataStore


class DataStoreVerifier:
    """Accept a bearer token whose hash is stored in the data directory."""

    def __init__(self, store: DataStore) -> None:
        self._store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        info = self._store.authenticate_token(token)
        if info is None:
            return None
        return AccessToken(token=info.id, client_id=info.id, scopes=[])


class DenyAllVerifier:
    """Used when HTTP is started without a data directory, so nothing is accepted."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return None


class OAuthMcpVerifier:
    """MCP OAuth extension point. Not implemented."""

    async def verify_token(self, token: str) -> AccessToken | None:
        raise NotImplementedError("MCP OAuth is not implemented")
