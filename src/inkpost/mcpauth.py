"""Bearer tokens for MCP over HTTP. Manual tokens and OAuth access tokens both work."""

from __future__ import annotations

from typing import Any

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


class CombinedVerifier:
    """OAuth access tokens first, then a console-issued Bearer token for the same resource."""

    def __init__(self, store: DataStore, provider: Any, resource: str) -> None:
        self._manual = DataStoreVerifier(store)
        self._provider = provider
        self._resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        access = await self._provider.load_access_token(token)
        if access is not None:
            return access
        manual = await self._manual.verify_token(token)
        if manual is None:
            return None
        return AccessToken(
            token=manual.token,
            client_id=manual.client_id,
            scopes=list(manual.scopes),
            resource=self._resource,
            expires_at=manual.expires_at,
        )


class OAuthMcpVerifier:
    """Mailbox XOAUTH2 is still not implemented. MCP OAuth lives in ``inkpost.oauth``."""

    async def verify_token(self, token: str) -> AccessToken | None:
        raise NotImplementedError("mailbox XOAUTH2 is not implemented")
