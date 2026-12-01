"""OAuth 2.1 authorization server for the MCP HTTP port.

Discovery, registration, authorization, and token routes come from the installed
mcp SDK. This module stores only hashes, serves the consent page, and accepts
the public clients Cursor and Grok register.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import time
import urllib.parse
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenErrorResponse, TokenHandler
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import (
    _body_limited,
    _cors,
    build_metadata,
    cors_middleware,
    create_auth_routes,
    validate_issuer_url,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from pydantic import AnyHttpUrl, AnyUrl, BaseModel, ConfigDict
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route, request_response

from inkpost.config import AppConfig, parse_trusted_proxies
from inkpost.console_pages import render_oauth_consent, render_oauth_return
from inkpost.errors import ConfigError
from inkpost.mcpauth import CombinedVerifier, DataStoreVerifier
from inkpost.server import build_server
from inkpost.throttle import CONSENT_GLOBAL_LIMIT, throttle_for
from inkpost.vault import DataStore

_log = logging.getLogger("inkpost.oauth")

ACCESS_TTL = 60 * 60
REFRESH_TTL = 30 * 24 * 60 * 60
CODE_TTL = 10 * 60
SCOPE = "mail"
MAX_CLIENTS = 50
MAX_CLIENT_NAME = 64
MAX_REDIRECTS = 10
MAX_REDIRECT_LEN = 512
REGISTER_BODY_LIMIT = 8 * 1024
PENDING_PER_CLIENT = 5
LAST_USED_INTERVAL = 5 * 60
CLIENT_IDLE_TTL = 24 * 60 * 60
REGISTER_IP_LIMIT = 10
REGISTER_GLOBAL_LIMIT = 30
AUTHORIZE_IP_LIMIT = 30
AUTHORIZE_GLOBAL_LIMIT = 100
CONSENT_GLOBAL_BUCKET = "consent-global"
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*$")
_DANGEROUS_SCHEMES = frozenset(
    {
        "javascript",
        "x-javascript",
        "data",
        "file",
        "vbscript",
        "about",
        "blob",
        "filesystem",
        "intent",
        "view-source",
        "ftp",
        "ws",
        "wss",
        "chrome",
        "edge",
        "jar",
        "mailto",
        "tel",
        "sms",
    }
)
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
# Accepted on registration but dropped: never stored, echoed, or shown.
# Grok Bot (Cursor) sends logo_uri in its DCR metadata.
_DROPPED_FIELDS = ("logo_uri", "jwks", "jwks_uri")
MAX_LOGGED_REASON = 200
BEARER_ONLY_HINT = (
    "OAuth 未开启。请在 config.toml 设置 [server] public_url，或设置环境变量 "
    "INKPOST_PUBLIC_URL（例如 https://mail.example.com）。反代时必须配置。"
    "当前只接受手动 Bearer 令牌。"
)


@dataclass(frozen=True)
class RegisteredClient:
    client_id: str
    name: str
    registered_at: int
    last_used_at: int | None


def resolve_public_url(config: AppConfig, environ: Mapping[str, str] | None = None) -> str | None:
    """Issuer origin. The environment wins over ``[server] public_url``."""
    env = environ if environ is not None else os.environ
    raw = env.get("INKPOST_PUBLIC_URL", "").strip() or (config.public_url or "").strip()
    if not raw:
        return None
    candidate = raw.rstrip("/")
    try:
        parsed = AnyHttpUrl(candidate)
        validate_issuer_url(parsed)
    except (ValueError, Exception) as exc:
        _log.warning(
            "public_url %r is not a usable issuer (%s). OAuth stays off. "
            "Use https://your-domain, or http://127.0.0.1 / http://localhost for local.",
            raw,
            exc,
        )
        return None
    return str(parsed).rstrip("/")


def redirect_allowed(uri: str) -> bool:
    """https off loopback, http only on loopback, other schemes except dangerous ones."""
    if any(ch in uri for ch in "\r\n\x00") or len(uri) > MAX_REDIRECT_LEN:
        return False
    parsed = urlsplit(uri)
    if parsed.fragment or parsed.username is not None or parsed.password is not None:
        return False
    scheme = parsed.scheme.lower()
    if not _SCHEME_RE.fullmatch(scheme) or scheme in _DANGEROUS_SCHEMES:
        return False
    host = (parsed.hostname or "").lower()
    if scheme == "http":
        return host in _LOOPBACK
    if scheme == "https":
        return bool(host)
    rest = uri.split(":", 1)[1] if ":" in uri else ""
    return bool(rest)


def form_action_source(uri: str) -> str:
    """CSP form-action source for one redirect: an origin, or a scheme like ``cursor:``."""
    parsed = urlsplit(uri)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"} and parsed.hostname:
        if parsed.port:
            return f"{scheme}://{parsed.hostname.lower()}:{parsed.port}"
        return f"{scheme}://{parsed.hostname.lower()}"
    return f"{scheme}:"


def _frame_headers(redirect_uri: str | None = None) -> dict[str, str]:
    sources = ["'self'"]
    if redirect_uri:
        source = form_action_source(redirect_uri)
        if source not in sources:
            sources.append(source)
    policy = (
        "frame-ancestors 'none'; default-src 'none'; style-src 'unsafe-inline'; "
        f"form-action {' '.join(sources)}; base-uri 'none'"
    )
    return {
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": policy,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _same_resource(value: str, expected: str) -> bool:
    return value.strip().rstrip("/") == expected.rstrip("/")


def _blank() -> dict[str, Any]:
    return {
        "version": 1,
        "clients": [],
        "last_used": {},
        "codes": [],
        "pending": [],
        "access": [],
        "refresh": [],
    }


class OAuthStore:
    """Hashes of codes and tokens. The raw values are never written."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.directory / "oauth.lock", os.O_RDWR | os.O_CREAT, 0o600)
        os.fchmod(fd, 0o600)
        self._fd = fd

    @contextmanager
    def _locked(self) -> Iterator[None]:
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(self._fd, fcntl.LOCK_UN)

    def _read(self) -> dict[str, Any]:
        path = self.directory / "oauth.json"
        if not path.is_file():
            return _blank()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ConfigError("oauth store is invalid") from None
        if not isinstance(data, dict):
            raise ConfigError("oauth store is invalid")
        for key, kind in (
            ("clients", list),
            ("codes", list),
            ("pending", list),
            ("access", list),
            ("refresh", list),
        ):
            if not isinstance(data.get(key), kind):
                raise ConfigError("oauth store is invalid")
        if not isinstance(data.get("last_used"), dict):
            raise ConfigError("oauth store is invalid")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        path = self.directory / "oauth.json"
        tmp = path.with_name(".oauth.json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        os.chmod(path, 0o600)

    def _change(self, mutate: Callable[[dict[str, Any]], Any]) -> Any:
        with self._locked():
            data = self._read()
            before = _stable(data)
            _purge(data)
            result = mutate(data)
            if _stable(data) != before:
                self._write(data)
            return result

    def save_client(self, client: OAuthClientInformationFull) -> None:
        if client.token_endpoint_auth_method != "none":
            raise RegistrationError(
                "invalid_client_metadata",
                "only public clients (token_endpoint_auth_method none) are accepted",
            )
        dumped = client.model_dump(mode="json")
        dumped.pop("client_secret", None)
        dumped.pop("client_secret_expires_at", None)
        for field in _DROPPED_FIELDS:
            dumped.pop(field, None)

        def mutate(data: dict[str, Any]) -> bool:
            rows = [row for row in data["clients"] if row.get("client_id") != client.client_id]
            if len(rows) >= MAX_CLIENTS:
                return False
            rows.append(dumped)
            data["clients"] = rows
            return True

        if not self._change(mutate):
            raise RegistrationError(
                "invalid_client_metadata",
                f"at most {MAX_CLIENTS} clients can be registered",
            )

    def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self._locked():
            data = self._read()
        for row in data["clients"]:
            if isinstance(row, dict) and row.get("client_id") == client_id:
                return OAuthClientInformationFull.model_validate(row)
        return None

    def clients(self) -> tuple[RegisteredClient, ...]:
        with self._locked():
            data = self._read()
        found: list[RegisteredClient] = []
        for row in data["clients"]:
            if not isinstance(row, dict) or not isinstance(row.get("client_id"), str):
                continue
            client_id = row["client_id"]
            name = row.get("client_name")
            if not isinstance(name, str) or not name.strip():
                name = "未命名客户端"
            registered = row.get("client_id_issued_at")
            used = data["last_used"].get(client_id)
            found.append(
                RegisteredClient(
                    client_id=client_id,
                    name=name,
                    registered_at=int(registered) if isinstance(registered, int) else 0,
                    last_used_at=int(used) if isinstance(used, int) else None,
                )
            )
        return tuple(found)

    def touch(self, client_id: str) -> None:
        """Persist last-used at most once every five minutes for this client."""

        def mutate(data: dict[str, Any]) -> None:
            if not any(row.get("client_id") == client_id for row in data["clients"]):
                return
            now = int(time.time())
            previous = data["last_used"].get(client_id)
            if isinstance(previous, int) and now - previous < LAST_USED_INTERVAL:
                return
            data["last_used"][client_id] = now

        self._change(mutate)

    def revoke_tokens(self, client_id: str) -> None:
        """Drop this client's codes and tokens. The registration stays."""

        def mutate(data: dict[str, Any]) -> None:
            for key in ("codes", "pending", "access", "refresh"):
                data[key] = [row for row in data[key] if row.get("client_id") != client_id]

        self._change(mutate)

    def revoke_client(self, client_id: str) -> bool:
        def mutate(data: dict[str, Any]) -> bool:
            before = len(data["clients"])
            data["clients"] = [row for row in data["clients"] if row.get("client_id") != client_id]
            if len(data["clients"]) == before:
                return False
            data["last_used"].pop(client_id, None)
            for key in ("codes", "pending", "access", "refresh"):
                data[key] = [row for row in data[key] if row.get("client_id") != client_id]
            return True

        return bool(self._change(mutate))

    def save_pending(self, txn: str, record: dict[str, Any]) -> None:
        digest = _digest(txn)

        def mutate(data: dict[str, Any]) -> None:
            data["pending"] = [row for row in data["pending"] if row.get("digest") != digest]
            client_id = record.get("client_id")
            same = [row for row in data["pending"] if row.get("client_id") == client_id]
            if len(same) >= PENDING_PER_CLIENT:
                oldest = min(same, key=lambda row: float(row.get("expires_at", 0)))
                data["pending"] = [
                    row for row in data["pending"] if row.get("digest") != oldest.get("digest")
                ]
            data["pending"].append({"digest": digest, **record})

        self._change(mutate)

    def pending(self, txn: str) -> dict[str, Any] | None:
        digest = _digest(txn)
        with self._locked():
            data = self._read()
        row = _match(data["pending"], digest)
        if row is None or float(row.get("expires_at", 0)) < time.time():
            return None
        return row

    def set_csrf(self, txn: str, csrf_hash: str) -> bool:
        digest = _digest(txn)

        def mutate(data: dict[str, Any]) -> bool:
            row = _match(data["pending"], digest)
            if row is None:
                return False
            row["csrf_hash"] = csrf_hash
            return True

        return bool(self._change(mutate))

    def delete_pending(self, txn: str) -> None:
        digest = _digest(txn)

        def mutate(data: dict[str, Any]) -> None:
            data["pending"] = [row for row in data["pending"] if row.get("digest") != digest]

        self._change(mutate)

    def save_code(self, raw: str, record: dict[str, Any]) -> None:
        digest = _digest(raw)

        def mutate(data: dict[str, Any]) -> None:
            data["codes"].append({"digest": digest, **record})

        self._change(mutate)

    def peek_code(self, raw: str) -> dict[str, Any] | None:
        with self._locked():
            data = self._read()
        return _match(data["codes"], _digest(raw))

    def claim_code(self, raw: str, family_id: str) -> dict[str, Any] | None:
        """Mark a code used and remember which token family it issued.

        A second presentation revokes that family and returns ``{"reused": True}``.
        """
        digest = _digest(raw)

        def mutate(data: dict[str, Any]) -> dict[str, Any] | None:
            row = _match(data["codes"], digest)
            if row is None:
                return None
            if row.get("consumed"):
                _drop_family(data, str(row.get("family_id") or ""))
                return {"reused": True}
            snapshot = dict(row)
            row["consumed"] = True
            row["family_id"] = family_id
            row["keep_until"] = time.time() + ACCESS_TTL
            return snapshot

        return self._change(mutate)

    def drop_family(self, family_id: str) -> None:
        def mutate(data: dict[str, Any]) -> None:
            _drop_family(data, family_id)

        self._change(mutate)

    def revoke_family_for_token(self, raw: str, client_id: str) -> None:
        digest = _digest(raw)

        def mutate(data: dict[str, Any]) -> None:
            for key in ("access", "refresh"):
                row = _match(data[key], digest)
                if row is not None and row.get("client_id") == client_id:
                    _drop_family(data, str(row.get("family_id") or ""))
                    return

        self._change(mutate)

    def save_family(
        self,
        *,
        client_id: str,
        scopes: list[str],
        resource: str,
        family_id: str,
    ) -> tuple[str, str]:
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        now = int(time.time())

        def mutate(data: dict[str, Any]) -> None:
            data["access"].append(
                {
                    "digest": _digest(access),
                    "client_id": client_id,
                    "scopes": scopes,
                    "resource": resource,
                    "expires_at": now + ACCESS_TTL,
                    "family_id": family_id,
                }
            )
            data["refresh"].append(
                {
                    "digest": _digest(refresh),
                    "client_id": client_id,
                    "scopes": scopes,
                    "resource": resource,
                    "expires_at": now + REFRESH_TTL,
                    "family_id": family_id,
                    "used": False,
                }
            )
            if any(row.get("client_id") == client_id for row in data["clients"]):
                data["last_used"][client_id] = now

        self._change(mutate)
        return access, refresh

    def access_row(self, raw: str) -> dict[str, Any] | None:
        with self._locked():
            data = self._read()
        row = _match(data["access"], _digest(raw))
        if row is None or int(row.get("expires_at", 0)) < int(time.time()):
            return None
        return row

    def remember_access(
        self,
        raw: str,
        *,
        client_id: str,
        resource: str,
        scopes: list[str] | None = None,
    ) -> None:
        """Store one access token. Used when a token must carry a specific audience."""

        def mutate(data: dict[str, Any]) -> None:
            data["access"].append(
                {
                    "digest": _digest(raw),
                    "client_id": client_id,
                    "scopes": scopes or [SCOPE],
                    "resource": resource,
                    "expires_at": int(time.time()) + ACCESS_TTL,
                    "family_id": secrets.token_hex(8),
                }
            )

        self._change(mutate)

    def refresh_row(self, raw: str) -> dict[str, Any] | None:
        digest = _digest(raw)

        def mutate(data: dict[str, Any]) -> dict[str, Any] | None:
            row = _match(data["refresh"], digest)
            if row is None:
                return None
            if row.get("used"):
                _drop_family(data, str(row.get("family_id", "")))
                return {"replay": True}
            if int(row.get("expires_at", 0)) < int(time.time()):
                return None
            return dict(row)

        return self._change(mutate)

    def rotate_refresh(self, raw: str, scopes: list[str]) -> tuple[str, str]:
        digest = _digest(raw)
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        now = int(time.time())

        def mutate(data: dict[str, Any]) -> bool:
            row = _match(data["refresh"], digest)
            if row is None or row.get("used"):
                if row is not None:
                    _drop_family(data, str(row.get("family_id", "")))
                return False
            row["used"] = True
            family = str(row["family_id"])
            client_id = str(row["client_id"])
            resource = str(row["resource"])
            data["access"].append(
                {
                    "digest": _digest(access),
                    "client_id": client_id,
                    "scopes": scopes,
                    "resource": resource,
                    "expires_at": now + ACCESS_TTL,
                    "family_id": family,
                }
            )
            data["refresh"].append(
                {
                    "digest": _digest(refresh),
                    "client_id": client_id,
                    "scopes": scopes,
                    "resource": resource,
                    "expires_at": now + REFRESH_TTL,
                    "family_id": family,
                    "used": False,
                }
            )
            if any(item.get("client_id") == client_id for item in data["clients"]):
                data["last_used"][client_id] = now
            return True

        if not self._change(mutate):
            raise TokenError("invalid_grant", "refresh token replayed")
        return access, refresh


def _match(rows: list[Any], digest: str) -> dict[str, Any] | None:
    for row in rows:
        stored = row.get("digest") if isinstance(row, dict) else None
        if (
            isinstance(stored, str)
            and len(stored) == len(digest)
            and secrets.compare_digest(stored, digest)
        ):
            return row
    return None


def _drop_family(data: dict[str, Any], family_id: str) -> None:
    if not family_id:
        return
    data["access"] = [row for row in data["access"] if row.get("family_id") != family_id]
    data["refresh"] = [row for row in data["refresh"] if row.get("family_id") != family_id]


def _stable(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _purge(data: dict[str, Any]) -> None:
    """Drop expired rows. Used refresh tokens stay until that family is fully expired."""
    now = time.time()
    data["pending"] = [row for row in data["pending"] if float(row.get("expires_at", 0)) >= now]
    data["codes"] = [
        row
        for row in data["codes"]
        if float(row.get("keep_until", row.get("expires_at", 0))) >= now
    ]
    data["access"] = [row for row in data["access"] if int(row.get("expires_at", 0)) >= int(now)]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in data["refresh"]:
        grouped.setdefault(str(row.get("family_id") or ""), []).append(row)
    kept: list[dict[str, Any]] = []
    for rows in grouped.values():
        latest = max(int(row.get("expires_at", 0)) for row in rows)
        if latest < now:
            continue
        for row in rows:
            if row.get("used") or int(row.get("expires_at", 0)) >= int(now):
                kept.append(row)
    data["refresh"] = kept
    cutoff = now - CLIENT_IDLE_TTL
    stale: list[str] = []
    for row in data["clients"]:
        client_id = row.get("client_id")
        if not isinstance(client_id, str):
            continue
        if data["last_used"].get(client_id) is not None:
            continue
        issued = row.get("client_id_issued_at")
        if isinstance(issued, int) and issued < cutoff:
            stale.append(client_id)
    if not stale:
        return
    data["clients"] = [row for row in data["clients"] if row.get("client_id") not in stale]
    for client_id in stale:
        data["last_used"].pop(client_id, None)
        for key in ("codes", "pending", "access", "refresh"):
            data[key] = [row for row in data[key] if row.get("client_id") != client_id]


class InkpostAuthorizationServer:
    """SDK provider plus the Chinese consent page on the MCP port."""

    def __init__(self, vault: DataStore, public_url: str) -> None:
        self.vault = vault
        self.store = OAuthStore(vault.directory)
        self.public_url = public_url.rstrip("/")
        self.resource = f"{self.public_url}/mcp"
        self._throttle = throttle_for(vault.directory)

    async def _io(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run store or scrypt work off the event loop."""
        return await anyio.to_thread.run_sync(partial(func, *args, **kwargs))

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await self._io(self.store.get_client, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if client_info.token_endpoint_auth_method != "none":
            raise RegistrationError(
                "invalid_client_metadata",
                "only public clients (token_endpoint_auth_method none) are accepted",
            )
        name = client_info.client_name or ""
        if len(name) > MAX_CLIENT_NAME:
            raise RegistrationError(
                "invalid_client_metadata",
                f"client_name must be at most {MAX_CLIENT_NAME} characters",
            )
        uris = [str(item) for item in client_info.redirect_uris or []]
        if not uris or len(uris) > MAX_REDIRECTS or any(not redirect_allowed(uri) for uri in uris):
            raise RegistrationError(
                "invalid_redirect_uri",
                "redirect_uri must be https, loopback http, or a non-dangerous custom scheme",
            )
        await self._io(self.store.save_client, client_info)

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource and not _same_resource(params.resource, self.resource):
            raise AuthorizeError("invalid_target", "resource does not match this server")
        txn = secrets.token_urlsafe(32)
        scopes = list(params.scopes or [SCOPE])
        await self._io(
            self.store.save_pending,
            txn,
            {
                "client_id": client.client_id,
                "scopes": scopes,
                "code_challenge": params.code_challenge,
                "redirect_uri": str(params.redirect_uri),
                "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
                "resource": self.resource,
                "state": params.state,
                "expires_at": time.time() + CODE_TTL,
            },
        )
        query = urllib.parse.urlencode({"txn": txn})
        return f"{self.public_url}/oauth/consent?{query}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await self._io(self.store.peek_code, authorization_code)
        if row is None or row.get("client_id") != client.client_id:
            return None
        if row.get("consumed"):
            family = secrets.token_hex(16)
            await self._io(self.store.claim_code, authorization_code, family)
            return None
        if float(row.get("expires_at", 0)) < time.time():
            return None
        return _code_model(authorization_code, row)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        family_id = secrets.token_hex(16)
        row = await self._io(self.store.claim_code, authorization_code.code, family_id)
        if row is None or row.get("reused") or row.get("client_id") != client.client_id:
            raise TokenError("invalid_grant", "authorization code does not exist")
        if str(row.get("resource", "")) != self.resource:
            raise TokenError("invalid_target", "resource does not match this server")
        access, refresh = await self._io(
            partial(
                self.store.save_family,
                client_id=client.client_id,
                scopes=list(row.get("scopes") or [SCOPE]),
                resource=self.resource,
                family_id=family_id,
            )
        )
        return _token(access, refresh, list(row.get("scopes") or [SCOPE]))

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        row = await self._io(self.store.refresh_row, refresh_token)
        if row is None or row.get("replay") or row.get("client_id") != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=list(row.get("scopes") or [SCOPE]),
            expires_at=int(row["expires_at"]),
            resource=str(row.get("resource") or self.resource),
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        try:
            access, refresh = await self._io(self.store.rotate_refresh, refresh_token.token, scopes)
        except TokenError:
            raise
        return _token(access, refresh, scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = await self._io(self.store.access_row, token)
        if row is None:
            return None
        resource = str(row.get("resource") or "")
        if not _same_resource(resource, self.resource):
            return None
        client_id = str(row.get("client_id") or "")
        await self._io(self.store.touch, client_id)
        return AccessToken(
            token=client_id or "oauth",
            client_id=client_id or "oauth",
            scopes=list(row.get("scopes") or [SCOPE]),
            expires_at=int(row["expires_at"]),
            resource=self.resource,
            claims={"family_id": str(row.get("family_id") or "")},
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        family = ""
        claims = getattr(token, "claims", None)
        if isinstance(claims, dict):
            family = str(claims.get("family_id") or "")
        if family:
            await self._io(self.store.drop_family, family)
            return
        if token.client_id:
            await self._io(self.store.revoke_family_for_token, token.token, token.client_id)

    def routes(self) -> list[Route]:
        issuer = _issuer_url(self.public_url)
        options = ClientRegistrationOptions(
            enabled=True,
            valid_scopes=[SCOPE],
            default_scopes=[SCOPE],
        )
        revocation = RevocationOptions(enabled=False)
        metadata = build_metadata(issuer, None, options, revocation)
        metadata = _issuer_metadata(metadata, self.public_url)
        metadata.token_endpoint_auth_methods_supported = ["none"]
        metadata.revocation_endpoint = AnyHttpUrl(f"{self.public_url}/revoke")
        metadata.revocation_endpoint_auth_methods_supported = ["none"]
        routes = create_auth_routes(
            self,
            issuer,
            client_registration_options=options,
            revocation_options=revocation,
        )
        for index, route in enumerate(routes):
            if getattr(route, "path", None) == "/.well-known/oauth-authorization-server":
                routes[index] = Route(
                    "/.well-known/oauth-authorization-server",
                    endpoint=cors_middleware(MetadataHandler(metadata).handle, ["GET", "OPTIONS"]),
                    methods=["GET", "OPTIONS"],
                )
                break
        token_handler = TokenHandler(self, ClientAuthenticator(self))
        for index, route in enumerate(routes):
            if getattr(route, "path", None) == "/token":
                routes[index] = Route(
                    "/token",
                    endpoint=_cors(
                        _body_limited(request_response(self._token_endpoint(token_handler))),
                        ["POST", "OPTIONS"],
                    ),
                    methods=["POST", "OPTIONS"],
                )
                break
        self._registration_options = options
        replacements = {
            "/authorize": Route(
                "/authorize",
                endpoint=_body_limited(request_response(self._authorize)),
                methods=["GET", "POST"],
            ),
            "/register": Route(
                "/register",
                endpoint=_cors(
                    _body_limited(request_response(self._register)),
                    ["POST", "OPTIONS"],
                ),
                methods=["POST", "OPTIONS"],
            ),
        }
        for index, route in enumerate(routes):
            replacement = replacements.get(getattr(route, "path", None))
            if replacement is not None:
                routes[index] = replacement
        routes.append(
            Route(
                "/revoke",
                endpoint=_cors(
                    _body_limited(request_response(self._revoke)),
                    ["POST", "OPTIONS"],
                ),
                methods=["POST", "OPTIONS"],
            )
        )
        resource = canonical_resource_metadata(self.public_url)
        routes.append(
            Route(
                "/.well-known/oauth-protected-resource",
                endpoint=cors_middleware(
                    ProtectedResourceMetadataHandler(resource).handle,
                    ["GET", "OPTIONS"],
                ),
                methods=["GET", "OPTIONS"],
            )
        )
        routes.append(
            Route(
                "/oauth/consent",
                endpoint=_body_limited(request_response(self._consent)),
                methods=["GET", "POST"],
            )
        )
        return routes

    def _token_endpoint(self, handler: TokenHandler):
        resource = self.resource

        async def handle(request: Request) -> Response:
            form: Any = None
            try:
                form = await request.form()
            except Exception:
                form = None
            requested = form.get("resource") if form is not None else None
            if (
                isinstance(requested, str)
                and requested.strip()
                and not _same_resource(requested, resource)
            ):
                return PydanticJSONResponse(
                    content=TokenErrorResponse(
                        error="invalid_target",
                        error_description="resource does not match this server",
                    ),
                    status_code=400,
                    headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
                )
            return await handler.handle(request)

        return handle

    async def _authorize(self, request: Request) -> Response:
        ip = _peer(request)
        if not self._throttle.allow(f"authorize:{ip}", AUTHORIZE_IP_LIMIT):
            return _html(429, render_oauth_consent(error="尝试次数太多，请 10 分钟后再试。"))
        if not self._throttle.allow("authorize-global", AUTHORIZE_GLOBAL_LIMIT):
            return _html(429, render_oauth_consent(error="尝试次数太多，请 10 分钟后再试。"))
        response = await AuthorizationHandler(self).handle(request)
        if isinstance(response, RedirectResponse):
            location = response.headers.get("location", "")
            if location.startswith(f"{self.public_url}/oauth/consent?"):
                return response
            return _html(400, render_oauth_consent(error="授权请求无效。请从客户端重新开始。"))
        return response

    async def _register(self, request: Request) -> Response:
        ip = _peer(request)
        if not self._throttle.allow(
            f"register:{ip}", REGISTER_IP_LIMIT
        ) or not self._throttle.allow("register-global", REGISTER_GLOBAL_LIMIT):
            return _oauth_error(429, "invalid_client_metadata", "too many registrations")
        body = await request.body()
        if len(body) > REGISTER_BODY_LIMIT:
            response = _oauth_error(
                413, "invalid_client_metadata", "registration body is too large"
            )
            _log_registration_failure(ip, response)
            return response
        payload, problem = _registration_payload(body)
        if problem or payload is None:
            response = _oauth_error(400, "invalid_client_metadata", problem or "invalid body")
            _log_registration_failure(ip, response)
            return response
        handler = RegistrationHandler(self, options=self._registration_options)
        response = await handler.handle(_with_body(request, json.dumps(payload).encode()))
        if response.status_code >= 400:
            _log_registration_failure(ip, response)
        return response

    async def _revoke(self, request: Request) -> Response:
        try:
            form = await request.form()
        except Exception:
            form = {}
        client_id = form.get("client_id")
        token = form.get("token")
        if (
            not isinstance(client_id, str)
            or not client_id
            or not isinstance(token, str)
            or not token
        ):
            return _oauth_error(400, "invalid_request", "token and client_id are required")
        client = await self.get_client(client_id)
        if client is None or client.token_endpoint_auth_method != "none":
            return _oauth_error(401, "invalid_client", "unknown client")
        await self._io(self.store.revoke_family_for_token, token, client_id)
        return Response(
            status_code=200,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    async def _consent(self, request: Request) -> Response:
        if request.method == "GET":
            return await self._consent_get(request)
        form = await request.form()
        values = {key: form.get(key) for key in ("txn", "csrf", "decision", "password")}
        text = {key: value if isinstance(value, str) else "" for key, value in values.items()}
        return await self._consent_post(request, text)

    async def _consent_get(self, request: Request) -> Response:
        txn = request.query_params.get("txn", "")
        pending = await self._io(self.store.pending, txn) if txn else None
        if pending is None:
            return _html(400, render_oauth_consent(error="授权请求已过期，请从客户端重新开始。"))
        client = await self._io(self.store.get_client, str(pending["client_id"]))
        if client is None:
            return _html(400, render_oauth_consent(error="客户端已不存在。"))
        redirect = str(pending["redirect_uri"])
        csrf = secrets.token_urlsafe(32)
        await self._io(self.store.set_csrf, txn, _digest(csrf))
        page = render_oauth_consent(
            csrf=csrf,
            txn=txn,
            client_name=_client_name(client),
            redirect_uri=redirect,
            needs_password=self.vault.admin_is_set(),
        )
        response = _html(200, page, redirect)
        response.set_cookie(
            "inkpost_oauth_csrf",
            csrf,
            max_age=CODE_TTL,
            httponly=True,
            samesite="lax",
            path="/oauth/consent",
        )
        return response

    async def _consent_post(self, request: Request, form: dict[str, str]) -> Response:
        txn = form.get("txn", "")
        pending = await self._io(self.store.pending, txn) if txn else None
        if pending is None:
            return _html(400, render_oauth_consent(error="授权请求已过期，请从客户端重新开始。"))
        cookie = request.cookies.get("inkpost_oauth_csrf", "")
        if not _csrf_ok(str(pending.get("csrf_hash", "")), form.get("csrf", ""), cookie):
            return _html(403, render_oauth_consent(error="提交已过期，请刷新页面后重试。"))
        client = await self._io(self.store.get_client, str(pending["client_id"]))
        if client is None:
            return _html(400, render_oauth_consent(error="客户端已不存在。"))
        redirect = str(pending["redirect_uri"])
        state = pending.get("state") if isinstance(pending.get("state"), str) else None
        if form.get("decision") == "deny":
            await self._io(self.store.delete_pending, txn)
            target = construct_redirect_uri(
                redirect,
                error="access_denied",
                error_description="the resource owner denied the request",
                state=state,
            )
            return _return_page(target)
        if not self.vault.admin_is_set():
            return _html(
                400,
                render_oauth_consent(
                    csrf=form.get("csrf", ""),
                    txn=txn,
                    client_name=_client_name(client),
                    redirect_uri=redirect,
                    needs_password=False,
                    error="请先在控制台设置管理员口令。",
                ),
                redirect,
            )
        ip = _peer(request)
        if self._throttle.blocked(CONSENT_GLOBAL_BUCKET, CONSENT_GLOBAL_LIMIT):
            _log.warning("oauth consent global failure budget exhausted")
            return _html(
                429, render_oauth_consent(error="尝试次数太多，请 10 分钟后再试。"), redirect
            )
        if not self._throttle.reserve(f"consent:{ip}"):
            return _html(
                429, render_oauth_consent(error="尝试次数太多，请 10 分钟后再试。"), redirect
            )
        if not self._throttle.try_slot():
            return _html(
                503,
                render_oauth_consent(error="服务器正忙，请稍后再试。"),
                redirect,
            )
        try:
            ok = await self._io(self.vault.admin_password_ok, form.get("password", ""))
        finally:
            self._throttle.release_slot()
        if not ok:
            self._throttle.add_failure(CONSENT_GLOBAL_BUCKET)
            _log.info("oauth consent rejected from %s", ip)
            fresh = secrets.token_urlsafe(32)
            await self._io(self.store.set_csrf, txn, _digest(fresh))
            page = render_oauth_consent(
                csrf=fresh,
                txn=txn,
                client_name=_client_name(client),
                redirect_uri=redirect,
                needs_password=True,
                error="口令不正确",
            )
            response = _html(401, page, redirect)
            response.set_cookie(
                "inkpost_oauth_csrf",
                fresh,
                max_age=CODE_TTL,
                httponly=True,
                samesite="lax",
                path="/oauth/consent",
            )
            return response
        self._throttle.clear(f"consent:{ip}")
        raw_code = secrets.token_urlsafe(32)
        await self._io(
            self.store.save_code,
            raw_code,
            {
                "client_id": client.client_id,
                "scopes": list(pending.get("scopes") or [SCOPE]),
                "expires_at": time.time() + CODE_TTL,
                "code_challenge": pending["code_challenge"],
                "redirect_uri": redirect,
                "redirect_uri_provided_explicitly": bool(
                    pending.get("redirect_uri_provided_explicitly")
                ),
                "resource": self.resource,
            },
        )
        await self._io(self.store.delete_pending, txn)
        target = construct_redirect_uri(redirect, code=raw_code, state=state)
        return _return_page(target)


def _code_model(raw: str, row: dict[str, Any]) -> AuthorizationCode:
    return AuthorizationCode(
        code=raw,
        scopes=list(row.get("scopes") or [SCOPE]),
        expires_at=float(row["expires_at"]),
        client_id=str(row["client_id"]),
        code_challenge=str(row["code_challenge"]),
        redirect_uri=AnyUrl(str(row["redirect_uri"])),
        redirect_uri_provided_explicitly=bool(row.get("redirect_uri_provided_explicitly", True)),
        resource=str(row.get("resource") or ""),
    )


def _token(access: str, refresh: str, scopes: list[str]) -> OAuthToken:
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=ACCESS_TTL,
        refresh_token=refresh,
        scope=" ".join(scopes),
    )


def _client_name(client: OAuthClientInformationFull) -> str:
    name = client.client_name
    if isinstance(name, str) and name.strip():
        return name
    return "未命名客户端"


def _csrf_ok(stored_hash: str, form_value: str, cookie_value: str) -> bool:
    if not form_value or not cookie_value or len(form_value) != len(cookie_value):
        return False
    if not secrets.compare_digest(form_value, cookie_value):
        return False
    digest = _digest(form_value)
    if len(digest) != len(stored_hash):
        return False
    return secrets.compare_digest(digest, stored_hash)


def _html(status: int, page: str, redirect_uri: str | None = None) -> HTMLResponse:
    return HTMLResponse(page, status_code=status, headers=_frame_headers(redirect_uri))


def _return_page(target: str) -> HTMLResponse:
    return _html(200, render_oauth_return(redirect_uri=target), target)


def _peer(request: Request) -> str:
    if request.client is None or not request.client.host:
        return "unknown"
    return request.client.host


def _oauth_error(status: int, error: str, description: str) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _registration_payload(body: bytes) -> tuple[dict[str, Any] | None, str | None]:
    """Check a DCR body and return it without the fields we never keep."""
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "registration body must be JSON"
    if not isinstance(payload, dict):
        return None, "registration body must be a JSON object"
    problem = _registration_problem(payload)
    if problem:
        return None, problem
    return {key: value for key, value in payload.items() if key not in _DROPPED_FIELDS}, None


def _registration_problem(payload: dict[str, Any]) -> str | None:
    if payload.get("token_endpoint_auth_method") != "none":
        return "only public clients (token_endpoint_auth_method none) are accepted"
    name = payload.get("client_name")
    if name is not None and (not isinstance(name, str) or len(name) > MAX_CLIENT_NAME):
        return f"client_name must be at most {MAX_CLIENT_NAME} characters"
    uris = payload.get("redirect_uris")
    if (
        not isinstance(uris, list)
        or not uris
        or len(uris) > MAX_REDIRECTS
        or any(not isinstance(item, str) or len(item) > MAX_REDIRECT_LEN for item in uris)
    ):
        return (
            f"redirect_uris must contain 1 to {MAX_REDIRECTS} URIs "
            f"of at most {MAX_REDIRECT_LEN} characters"
        )
    return None


def _with_body(request: Request, body: bytes) -> Request:
    """A copy of ``request`` whose body is ``body`` (the cleaned registration JSON)."""
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(request.scope, receive)


def _log_registration_failure(ip: str, response: Response) -> None:
    """Log why /register refused a client: the error code and description only."""
    error, description = "unknown", ""
    try:
        parsed = json.loads(bytes(response.body))
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        error = str(parsed.get("error") or error)
        description = str(parsed.get("error_description") or "")
    _log.info(
        "oauth registration rejected from %s: %s %s: %s",
        ip,
        response.status_code,
        _printable(error)[:MAX_LOGGED_REASON],
        _printable(description)[:MAX_LOGGED_REASON],
    )


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in text)


def _issuer_url(public_url: str) -> AnyHttpUrl:
    class _Holder(BaseModel):
        model_config = ConfigDict(url_preserve_empty_path=True)
        url: AnyHttpUrl

    return _Holder.model_validate({"url": public_url.rstrip("/")}).url


def _issuer_metadata(metadata: OAuthMetadata, public_url: str) -> OAuthMetadata:
    raw = metadata.model_dump(mode="json")
    raw["issuer"] = public_url.rstrip("/")
    return OAuthMetadata.model_validate(raw)


def canonical_resource_metadata(public_url: str) -> ProtectedResourceMetadata:
    origin = public_url.rstrip("/")
    return ProtectedResourceMetadata.model_validate(
        {
            "resource": f"{origin}/mcp",
            "authorization_servers": [origin],
            "scopes_supported": [SCOPE],
            "resource_name": "Inkpost",
            "bearer_methods_supported": ["header"],
        }
    )


class ResourceMetadataHeader:
    """Force the 401 header to the root protected-resource document."""

    def __init__(self, app: Any, metadata_url: str) -> None:
        self.app = app
        self._url = metadata_url

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_rewrite(message: dict) -> None:
            if message.get("type") == "http.response.start":
                headers = []
                for key, value in message.get("headers", []):
                    if key.lower() == b"www-authenticate" and b"resource_metadata=" in value:
                        value = _rewrite_metadata(value, self._url)
                    headers.append((key, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_rewrite)


def _rewrite_metadata(value: bytes, url: str) -> bytes:
    text = value.decode("latin-1")
    safe = url.replace('"', "")
    replaced = re.sub(
        r'resource_metadata="[^"]*"',
        f'resource_metadata="{safe}"',
        text,
        count=1,
    )
    return replaced.encode("latin-1")


def attach_oauth(server: MCPServer, provider: InkpostAuthorizationServer) -> None:
    server._custom_starlette_routes.extend(provider.routes())


def assemble_http(
    config: AppConfig,
    service: Any,
    vault: DataStore,
    *,
    environ: Mapping[str, str] | None = None,
) -> tuple[MCPServer, str | None]:
    """Bearer-only unless a public URL is configured."""
    public = resolve_public_url(config, environ)
    if public is None:
        _log.warning("%s", BEARER_ONLY_HINT)
        return build_server(config, service, token_verifier=DataStoreVerifier(vault)), None
    provider = InkpostAuthorizationServer(vault, public)
    verifier = CombinedVerifier(vault, provider, provider.resource)
    server = build_server(config, service, token_verifier=verifier, public_url=public)
    attach_oauth(server, provider)
    _log.info("OAuth issuer %s resource %s", public, provider.resource)
    return server, public


def transport_security_for(public_url: str, bind_host: str) -> TransportSecuritySettings:
    """Allow the public host and loopback. Enabled even when the process binds all interfaces."""
    parsed = urlsplit(public_url)
    hostname = (parsed.hostname or "").lower()
    origin = f"{parsed.scheme}://{hostname}"
    if parsed.port:
        origin = f"{origin}:{parsed.port}"
    hosts = [
        hostname,
        f"{hostname}:*",
        "127.0.0.1",
        "127.0.0.1:*",
        "localhost",
        "localhost:*",
        "[::1]",
        "[::1]:*",
    ]
    if parsed.port:
        hosts.append(f"{hostname}:{parsed.port}")
    if bind_host and bind_host not in {"0.0.0.0", "::", ""}:
        hosts.extend((bind_host, f"{bind_host}:*"))
    origins = [
        origin,
        "http://127.0.0.1:*",
        "http://localhost:*",
        "http://[::1]:*",
        "https://127.0.0.1:*",
        "https://localhost:*",
    ]
    if parsed.scheme == "https":
        origins.append(f"https://{hostname}:*")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )


def resolve_trusted_proxies(
    config: AppConfig, environ: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """Proxy IPs allowed to set X-Forwarded-For. Empty means ignore forwarded headers."""
    env = environ if environ is not None else os.environ
    raw = env.get("INKPOST_TRUSTED_PROXIES", "").strip()
    if raw:
        return parse_trusted_proxies(raw)
    return config.trusted_proxies


def uvicorn_proxy_kwargs(proxies: tuple[str, ...]) -> dict[str, Any]:
    if proxies:
        return {"proxy_headers": True, "forwarded_allow_ips": ",".join(proxies)}
    return {"proxy_headers": False, "forwarded_allow_ips": ""}


def build_mcp_app(
    server: MCPServer,
    *,
    public_url: str | None,
    host: str = "127.0.0.1",
    json_response: bool = False,
    stateless_http: bool = False,
) -> Any:
    security = transport_security_for(public_url, host) if public_url else None
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        host=host,
        json_response=json_response,
        stateless_http=stateless_http,
        transport_security=security,
    )
    if public_url:
        _install_resource_metadata(app, public_url)
        canonical = f"{public_url.rstrip('/')}/.well-known/oauth-protected-resource"
        return ResourceMetadataHeader(app, canonical)
    return app


def _install_resource_metadata(app: Any, public_url: str) -> None:
    """Both protected-resource documents are the same, including the issuer string."""
    handler = cors_middleware(
        ProtectedResourceMetadataHandler(canonical_resource_metadata(public_url)).handle,
        ["GET", "OPTIONS"],
    )
    paths = (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    )
    fresh = [Route(path, endpoint=handler, methods=["GET", "OPTIONS"]) for path in paths]
    kept = [route for route in app.router.routes if getattr(route, "path", None) not in paths]
    app.router.routes[:] = fresh + kept
