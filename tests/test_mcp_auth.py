import asyncio
import json
from pathlib import Path

import pytest

from inkpost.config import AppConfig, Features
from inkpost.mcpauth import DataStoreVerifier, OAuthMcpVerifier
from inkpost.server import build_server
from inkpost.vault import DataStore
from tests.conftest import make_config


async def _call(app, headers: list[tuple[bytes, bytes]], body: bytes = b"") -> tuple[int, bytes]:
    messages: list[dict] = []
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    status = next(
        message["status"] for message in messages if message["type"] == "http.response.start"
    )
    body = b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    )
    return status, body


def _headers(token: str | None) -> list[tuple[bytes, bytes]]:
    rows = [(b"host", b"127.0.0.1:8000"), (b"content-type", b"application/json")]
    if token is not None:
        rows.append((b"authorization", b"Bearer " + token.encode()))
    return rows


def test_mcp_http_rejects_missing_bad_and_revoked_tokens(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    info, token = store.issue_token("grok")
    verifier = DataStoreVerifier(store)
    accepted = asyncio.run(verifier.verify_token(token))
    assert accepted is not None
    assert accepted.token == info.id
    assert token not in accepted.token
    config: AppConfig = make_config(send_email=False)
    server = build_server(
        AppConfig(accounts=(), features=Features(send_email=False), allowed_dir=config.allowed_dir),
        token_verifier=verifier,
    )
    app = server.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1")

    missing, missing_body = asyncio.run(_call(app, _headers(None)))
    assert missing == 401
    bad, bad_body = asyncio.run(_call(app, _headers("ink_not-a-real-token")))
    assert bad == 401
    assert b"ink_not-a-real-token" not in bad_body

    assert store.revoke_token(info.id)
    assert asyncio.run(verifier.verify_token(token)) is None
    revoked, revoked_body = asyncio.run(_call(app, _headers(token)))
    assert revoked == 401
    assert token.encode() not in revoked_body
    assert token.encode() not in missing_body


def test_valid_bearer_token_reaches_mcp_initialize(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    _info, token = store.issue_token("grok")
    config = make_config(send_email=False)
    server = build_server(
        AppConfig(accounts=(), features=Features(send_email=False), allowed_dir=config.allowed_dir),
        token_verifier=DataStoreVerifier(store),
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        host="127.0.0.1",
        json_response=True,
        stateless_http=True,
    )
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "inkpost-test", "version": "0"},
            },
        }
    ).encode()
    headers = _headers(token) + [
        (b"accept", b"application/json, text/event-stream"),
        (b"content-length", str(len(payload)).encode()),
    ]

    async def run():
        async with app.router.lifespan_context(app):
            return await _call(app, headers, payload)

    status, body = asyncio.run(run())
    assert status != 401
    assert status == 200
    assert token.encode() not in body
    assert b"inkpost" in body.lower() or b"protocolVersion" in body or b"serverInfo" in body


def test_oauth_mcp_verifier_is_not_implemented() -> None:
    with pytest.raises(NotImplementedError):
        asyncio.run(OAuthMcpVerifier().verify_token("token"))
