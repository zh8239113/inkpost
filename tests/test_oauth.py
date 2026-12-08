"""OAuth 2.1 on the MCP port. No network and no real mailbox."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from mcp.server.auth.provider import RegistrationError
from mcp.shared.auth import OAuthClientInformationFull
from starlette.testclient import TestClient

from inkpost.config import AppConfig, Features, load_config
from inkpost.console import ConsoleApp
from inkpost.errors import ConfigError
from inkpost.oauth import (
    CONSENT_GLOBAL_BUCKET,
    MAX_CLIENTS,
    MAX_REDIRECTS,
    OAuthStore,
    assemble_http,
    build_mcp_app,
    redirect_allowed,
    resolve_public_url,
    uvicorn_proxy_kwargs,
)
from inkpost.throttle import CONSENT_GLOBAL_LIMIT, LOGIN_LIMIT, throttle_for
from inkpost.vault import DataStore, apply_admin_env

PUBLIC = "https://mail.example.com"
RESOURCE = f"{PUBLIC}/mcp"
CURSOR_URIS = [
    "cursor://anysphere.cursor-mcp/oauth/callback",
    "https://www.cursor.com/agents/mcp/oauth/callback",
    "http://localhost:8787/callback",
]


def test_public_url_from_config_or_environment(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[features]
send_email = false

[server]
public_url = "https://mail.example.com"

[[accounts]]
id = "box"
provider = "qq"
address = "you@qq.com"
password_env = "INKPOST_QQ_PASSWORD"
mode = "readonly"
""",
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.public_url == "https://mail.example.com"
    assert resolve_public_url(loaded, {}) == "https://mail.example.com"
    assert (
        resolve_public_url(loaded, {"INKPOST_PUBLIC_URL": "http://127.0.0.1:9"})
        == "http://127.0.0.1:9"
    )


def test_redirect_policy() -> None:
    assert redirect_allowed("https://www.cursor.com/agents/mcp/oauth/callback")
    assert redirect_allowed("http://localhost:8787/callback")
    assert redirect_allowed("http://127.0.0.1/callback")
    assert redirect_allowed("http://[::1]:8787/callback")
    assert redirect_allowed("cursor://anysphere.cursor-mcp/oauth/callback")
    assert not redirect_allowed("http://example.com/callback")
    assert not redirect_allowed("javascript:alert(1)")
    assert not redirect_allowed("data:text/html,hi")
    assert not redirect_allowed("file:///tmp/x")
    assert not redirect_allowed("intent://x#Intent;scheme=http;end")
    assert not redirect_allowed("https://example.com/cb#frag")
    assert not redirect_allowed("https://user:pass@example.com/cb")
    assert not redirect_allowed("view-source:https://evil.com")
    assert not redirect_allowed("ftp://evil.com/cb")


def test_public_url_gates_oauth(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    _info, token = store.issue_token("hand")
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={})
    assert public is None
    app = build_mcp_app(
        server,
        public_url=None,
        json_response=True,
        stateless_http=True,
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        missing = client.post("/register", json={"redirect_uris": CURSOR_URIS})
        assert missing.status_code == 404
        status, _body = _initialize(client, token)
        assert status == 200

    invalid, rejected = assemble_http(
        config,
        None,
        store,
        environ={"INKPOST_PUBLIC_URL": "http://mail.example.com"},
    )
    assert rejected is None
    assert invalid is not None


def test_oauth_flow_refresh_replay_and_revoke(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={"INKPOST_PUBLIC_URL": PUBLIC})
    assert public == PUBLIC
    app = build_mcp_app(
        server,
        public_url=public,
        json_response=True,
        stateless_http=True,
    )
    with TestClient(app, base_url=PUBLIC, client=("127.0.0.1", 50000)) as client:
        anonymous = client.post("/mcp", headers={"accept": "application/json, text/event-stream"})
        assert anonymous.status_code == 401
        www = anonymous.headers["www-authenticate"]
        assert f'resource_metadata="{PUBLIC}/.well-known/oauth-protected-resource"' in www

        metadata = client.get("/.well-known/oauth-authorization-server").json()
        assert metadata["registration_endpoint"] == f"{PUBLIC}/register"
        assert metadata["code_challenge_methods_supported"] == ["S256"]
        assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
        assert metadata["issuer"] == PUBLIC
        assert not metadata["issuer"].endswith("/")
        assert "authorization_code" in metadata["grant_types_supported"]
        assert "refresh_token" in metadata["grant_types_supported"]
        assert "mail" in metadata["scopes_supported"]
        root = client.get("/.well-known/oauth-protected-resource")
        variant = client.get("/.well-known/oauth-protected-resource/mcp")
        assert root.status_code == 200
        assert variant.status_code == 200
        assert root.json() == variant.json()
        assert root.json()["resource"] == RESOURCE
        assert root.json()["authorization_servers"] == [metadata["issuer"]]
        assert root.json()["scopes_supported"] == ["mail"]
        assert root.json()["resource_name"] == "Inkpost"
        _host_info, host_token = store.issue_token("host-check")
        assert _host_status(client, app, b"evil.example", host_token) == 421
        assert _host_status(client, app, b"mail.example.com", host_token) != 421

        rejected = client.post(
            "/register",
            json={
                "redirect_uris": [
                    "cursor://anysphere.cursor-mcp/oauth/callback",
                    "http://example.com/callback",
                ],
                "token_endpoint_auth_method": "none",
            },
        )
        assert rejected.status_code == 400
        assert rejected.json()["error"] == "invalid_redirect_uri"
        script = client.post(
            "/register",
            json={
                "redirect_uris": ["javascript:alert(1)"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert script.status_code == 400

        created = client.post(
            "/register",
            json={
                "client_name": "Grok <bot>",
                "redirect_uris": CURSOR_URIS,
                "token_endpoint_auth_method": "none",
            },
        )
        assert created.status_code == 201
        client_id = created.json()["client_id"]
        assert "application_type" not in created.request.content.decode()
        verifier, challenge = _pkce()
        mismatch = client.get(
            "/authorize",
            params=_authorize_params(client_id, challenge, "http://127.0.0.1:9/callback"),
            follow_redirects=False,
        )
        assert mismatch.status_code == 400
        assert "location" not in {key.lower() for key in mismatch.headers}
        wrong_resource = client.get(
            "/authorize",
            params={
                **_authorize_params(client_id, challenge, CURSOR_URIS[2]),
                "resource": "https://evil.example/mcp",
            },
            follow_redirects=False,
        )
        assert wrong_resource.status_code == 400
        assert "location" not in {key.lower() for key in wrong_resource.headers}

        verifier, challenge = _pkce()
        start = client.get(
            "/authorize",
            params=_authorize_params(client_id, challenge, CURSOR_URIS[2]),
            follow_redirects=False,
        )
        assert start.status_code == 302
        consent = urlsplit(start.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        assert page.status_code == 200
        assert page.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert "http://localhost:8787" in page.headers["content-security-policy"]
        assert "Grok &lt;bot&gt;" in page.text
        assert "http://localhost:8787/callback" in page.text
        assert "<bot>" not in page.text
        txn = parse_qs(consent.query)["txn"][0]
        blocked = client.post(
            "/oauth/consent",
            data={"txn": txn, "decision": "allow", "password": "correct-horse"},
        )
        assert blocked.status_code == 403
        bad_password = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(page.text, "csrf"),
                "txn": txn,
                "decision": "allow",
                "password": "wrong-password",
            },
        )
        assert bad_password.status_code == 401
        assert "口令不正确" in bad_password.text
        agreed = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(bad_password.text, "csrf"),
                "txn": txn,
                "decision": "allow",
                "password": "correct-horse",
            },
            follow_redirects=False,
        )
        assert agreed.status_code == 200
        assert "http://localhost:8787" in agreed.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in agreed.headers["content-security-policy"]
        assert agreed.headers["x-frame-options"] == "DENY"
        assert 'http-equiv="refresh"' in agreed.text
        granted = parse_qs(urlsplit(_return_url(agreed.text)).query)
        code = granted["code"][0]
        assert granted["state"] == ["state-1"]
        mismatched = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CURSOR_URIS[2],
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": "https://evil.example/mcp",
            },
        )
        assert mismatched.status_code == 400
        assert mismatched.json()["error"] == "invalid_target"
        issued = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CURSOR_URIS[2],
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
        )
        assert issued.status_code == 200
        body = issued.json()
        access = body["access_token"]
        refresh = body["refresh_token"]
        assert body["token_type"] == "Bearer"
        status, payload = _initialize(client, access)
        assert status == 200
        assert b"inkpost" in payload.lower() or b"protocolVersion" in payload
        saved = (tmp_path / "oauth.json").read_text(encoding="utf-8")
        assert access not in saved
        assert refresh not in saved
        assert code not in saved

        rotated = client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
                "resource": RESOURCE,
            },
        )
        assert rotated.status_code == 200
        new_access = rotated.json()["access_token"]
        new_refresh = rotated.json()["refresh_token"]
        assert new_refresh != refresh
        status, _payload = _initialize(client, new_access)
        assert status == 200
        replay = client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
                "resource": RESOURCE,
            },
        )
        assert replay.status_code == 400
        chained = client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": new_refresh,
                "client_id": client_id,
                "resource": RESOURCE,
            },
        )
        assert chained.status_code == 400
        dead, _body = _initialize(client, new_access)
        assert dead == 401

        OAuthStore(tmp_path).remember_access(
            "audience-token",
            client_id=client_id,
            resource="https://evil.example/mcp",
        )
        foreign, _body = _initialize(client, "audience-token")
        assert foreign == 401

        _info, manual = store.issue_token("hand")
        manual_status, _body = _initialize(client, manual)
        assert manual_status == 200

        verifier, challenge = _pkce()
        again = client.get(
            "/authorize",
            params=_authorize_params(client_id, challenge, CURSOR_URIS[2], state="state-2"),
            follow_redirects=False,
        )
        consent = urlsplit(again.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        agreed = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(page.text, "csrf"),
                "txn": parse_qs(consent.query)["txn"][0],
                "decision": "allow",
                "password": "correct-horse",
            },
            follow_redirects=False,
        )
        code = parse_qs(urlsplit(_return_url(agreed.text)).query)["code"][0]
        issued = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CURSOR_URIS[2],
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
        )
        live = issued.json()["access_token"]
        revoked_token = client.post(
            "/revoke",
            data={"token": live, "client_id": client_id},
        )
        assert revoked_token.status_code == 200
        dead_family, _body = _initialize(client, live)
        assert dead_family == 401
        console = ConsoleApp(store, allow_public=True)
        session = _Console(console)
        home = session.follow(
            session.post(
                "/login",
                {"csrf": _csrf(session.text(session.get("/login"))), "password": "correct-horse"},
            )
        )
        assert "已授权的客户端" in session.text(home)
        clients_page = session.get("/oauth-clients")
        assert clients_page.status == 200
        assert "Grok &lt;bot&gt;" in session.text(clients_page)
        assert "<time datetime=" in session.text(clients_page)
        confirm = session.get(f"/oauth-clients/{client_id}/revoke")
        assert confirm.status == 200
        assert "确定吊销" in session.text(confirm)
        assert 'href="/oauth-clients"' in session.text(confirm)
        revoke_resp = session.post(
            f"/oauth-clients/{client_id}/revoke",
            {"csrf": _csrf(session.text(confirm))},
        )
        assert revoke_resp.status == 303
        assert dict(revoke_resp.headers)["Location"] == "/oauth-clients"
        revoked = session.follow(revoke_resp)
        assert "客户端已吊销" in session.text(revoked)
        assert client_id not in session.text(revoked)
        status, _body = _initialize(client, live)
        assert status == 401


def test_consent_failures_do_not_lock_the_console(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={"INKPOST_PUBLIC_URL": PUBLIC})
    app = build_mcp_app(server, public_url=public, json_response=True, stateless_http=True)
    with TestClient(app, base_url=PUBLIC, client=("127.0.0.1", 50000)) as client:
        created = client.post(
            "/register",
            json={
                "client_name": "limit",
                "redirect_uris": CURSOR_URIS,
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = created.json()["client_id"]
        _verifier, challenge = _pkce()
        start = client.get(
            "/authorize",
            params=_authorize_params(client_id, challenge, CURSOR_URIS[2]),
            follow_redirects=False,
        )
        consent = urlsplit(start.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        txn = parse_qs(consent.query)["txn"][0]
        csrf = _input(page.text, "csrf")
        for count in range(LOGIN_LIMIT):
            failed = client.post(
                "/oauth/consent",
                data={
                    "csrf": csrf,
                    "txn": txn,
                    "decision": "allow",
                    "password": "wrong-password",
                },
                headers={"x-forwarded-for": f"203.0.113.{count}"},
            )
            assert failed.status_code == 401
            csrf = _input(failed.text, "csrf")
        blocked = client.post(
            "/oauth/consent",
            data={"csrf": csrf, "txn": txn, "decision": "allow", "password": "correct-horse"},
            headers={"x-forwarded-for": "198.51.100.9"},
        )
        assert blocked.status_code == 429
        assert "尝试次数太多" in blocked.text

    console = _Console(ConsoleApp(store, allow_public=True))
    login = console.get("/login")
    entered = console.follow(
        console.post(
            "/login",
            {"csrf": _csrf(console.text(login)), "password": "correct-horse"},
        )
    )
    assert entered.status == 200
    assert "邮箱账号" in console.text(entered)


def test_consent_global_budget_does_not_lock_the_console(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    throttle = throttle_for(tmp_path)
    for _count in range(CONSENT_GLOBAL_LIMIT):
        throttle.add_failure(CONSENT_GLOBAL_BUCKET)
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={"INKPOST_PUBLIC_URL": PUBLIC})
    app = build_mcp_app(server, public_url=public, json_response=True, stateless_http=True)
    with TestClient(app, base_url=PUBLIC, client=("10.1.1.1", 50000)) as client:
        created = client.post(
            "/register",
            json={
                "redirect_uris": ["https://www.cursor.com/agents/mcp/oauth/callback"],
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = created.json()["client_id"]
        _verifier, challenge = _pkce()
        start = client.get(
            "/authorize",
            params=_authorize_params(
                client_id, challenge, "https://www.cursor.com/agents/mcp/oauth/callback"
            ),
            follow_redirects=False,
        )
        consent = urlsplit(start.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        blocked = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(page.text, "csrf"),
                "txn": parse_qs(consent.query)["txn"][0],
                "decision": "allow",
                "password": "correct-horse",
            },
        )
        assert blocked.status_code == 429
        assert "cursor:" not in blocked.headers["content-security-policy"]
        assert "https://www.cursor.com" in page.headers["content-security-policy"]

    console = _Console(ConsoleApp(store, allow_public=True))
    login = console.get("/login")
    entered = console.follow(
        console.post(
            "/login",
            {"csrf": _csrf(console.text(login)), "password": "correct-horse"},
        )
    )
    assert entered.status == 200


def test_registration_limits_storage_and_public_revoke(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={"INKPOST_PUBLIC_URL": PUBLIC})
    app = build_mcp_app(server, public_url=public, json_response=True, stateless_http=True)
    with TestClient(app, base_url=PUBLIC, client=("127.0.0.1", 9)) as client:
        huge = client.post(
            "/register",
            content=b'{"token_endpoint_auth_method":"none","redirect_uris":["https://a.example/cb"]}'
            + b" " * 9000,
            headers={"content-type": "application/json"},
        )
        assert huge.status_code == 413
        named = client.post(
            "/register",
            json={
                "client_name": "n" * 65,
                "redirect_uris": ["https://www.cursor.com/agents/mcp/oauth/callback"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert named.status_code == 400
        many = client.post(
            "/register",
            json={
                "redirect_uris": [
                    f"https://www.cursor.com/cb/{index}" for index in range(MAX_REDIRECTS + 1)
                ],
                "token_endpoint_auth_method": "none",
            },
        )
        assert many.status_code == 400
        secret = client.post(
            "/register",
            json={
                "redirect_uris": ["https://www.cursor.com/agents/mcp/oauth/callback"],
                "token_endpoint_auth_method": "client_secret_post",
            },
        )
        assert secret.status_code == 400
        intent = client.post(
            "/register",
            json={
                "redirect_uris": ["intent://x"],
                "token_endpoint_auth_method": "none",
            },
        )
        assert intent.status_code == 400
        created = client.post(
            "/register",
            json={
                "client_name": "cursor",
                "redirect_uris": [CURSOR_URIS[0]],
                "token_endpoint_auth_method": "none",
            },
        )
        assert created.status_code == 201
        saved = (tmp_path / "oauth.json").read_text(encoding="utf-8")
        assert "client_secret" not in saved
        verifier, challenge = _pkce()
        start = client.get(
            "/authorize",
            params=_authorize_params(created.json()["client_id"], challenge, CURSOR_URIS[0]),
            follow_redirects=False,
        )
        consent = urlsplit(start.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        assert "cursor:" in page.headers["content-security-policy"]
        agreed = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(page.text, "csrf"),
                "txn": parse_qs(consent.query)["txn"][0],
                "decision": "allow",
                "password": "correct-horse",
            },
            follow_redirects=False,
        )
        assert agreed.status_code == 200
        assert "cursor:" in agreed.headers["content-security-policy"]
        assert "cursor://anysphere.cursor-mcp/oauth/callback" in html.unescape(agreed.text)
        code = parse_qs(urlsplit(_return_url(agreed.text)).query)["code"][0]
        issued = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CURSOR_URIS[0],
                "client_id": created.json()["client_id"],
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
        )
        access = issued.json()["access_token"]
        reused = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CURSOR_URIS[0],
                "client_id": created.json()["client_id"],
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
        )
        assert reused.status_code == 400
        dead, _body = _initialize(client, access)
        assert dead == 401

    oauth = OAuthStore(tmp_path / "caps")
    now = int(time.time())
    for index in range(MAX_CLIENTS):
        oauth.save_client(
            OAuthClientInformationFull.model_validate(
                {
                    "client_id": f"c{index}",
                    "redirect_uris": ["https://www.cursor.com/agents/mcp/oauth/callback"],
                    "token_endpoint_auth_method": "none",
                    "client_id_issued_at": now,
                }
            )
        )
    try:
        oauth.save_client(
            OAuthClientInformationFull.model_validate(
                {
                    "client_id": "overflow",
                    "redirect_uris": ["https://www.cursor.com/agents/mcp/oauth/callback"],
                    "token_endpoint_auth_method": "none",
                    "client_id_issued_at": now,
                }
            )
        )
        raise AssertionError("client cap was not enforced")
    except RegistrationError as exc:
        assert exc.error == "invalid_client_metadata"
    for index in range(6):
        oauth.save_pending(
            f"txn-{index}",
            {"client_id": "c0", "expires_at": time.time() + 100 + index},
        )
    pending = json.loads((tmp_path / "caps" / "oauth.json").read_text(encoding="utf-8"))["pending"]
    assert len([row for row in pending if row.get("client_id") == "c0"]) == 5
    oauth.save_code(
        "expired-code",
        {
            "client_id": "c0",
            "expires_at": time.time() - 5,
            "scopes": ["mail"],
            "code_challenge": "x",
            "redirect_uri": "https://www.cursor.com/agents/mcp/oauth/callback",
        },
    )
    oauth.touch("c0")
    assert oauth.peek_code("expired-code") is None
    oauth.touch("c0")
    used = json.loads((tmp_path / "caps" / "oauth.json").read_text(encoding="utf-8"))["last_used"]
    stamp = used["c0"]
    oauth.touch("c0")
    again = json.loads((tmp_path / "caps" / "oauth.json").read_text(encoding="utf-8"))["last_used"]
    assert again["c0"] == stamp


def test_env_password_length_and_forwarded_header_switch(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    with pytest.raises(ConfigError, match="8"):
        apply_admin_env(store, {"INKPOST_ADMIN_PASSWORD": "short"})
    assert apply_admin_env(store, {"INKPOST_ADMIN_PASSWORD": "correct-horse"}) is True
    assert uvicorn_proxy_kwargs(()) == {"proxy_headers": False, "forwarded_allow_ips": ""}
    assert uvicorn_proxy_kwargs(("10.0.0.8",)) == {
        "proxy_headers": True,
        "forwarded_allow_ips": "10.0.0.8",
    }


# https://cursor.com/oauth/mcp-client.json as fetched 2026-12-01, minus client_id: what Grok Bot
# sends to /register. Inkpost used to answer 400 "logo_uri is not accepted".
GROK_BOT_DCR = {
    "client_name": "Cursor",
    "client_uri": "https://cursor.com",
    "logo_uri": (
        "https://ptht05hbb1ssoooe.public.blob.vercel-storage.com/assets/uploads/cursorlogomcpv3.svg"
    ),
    "redirect_uris": [
        "https://www.cursor.com/agents/mcp/oauth/callback",
        "https://www.cursor.com/bot/mcp/oauth/callback",
        "https://grok.com/connectors-oauth-exchange-code/",
        "http://localhost:8787/callback",
        "http://127.0.0.1:8787/callback",
    ],
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
    "token_endpoint_auth_method": "none",
    "client_ip_ranges_uri": "https://cursor.com/oauth/mcp-client-ip-ranges.json",
}


def test_grok_bot_registration_is_accepted_without_logo(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="inkpost.oauth")
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    config = _config(tmp_path)
    server, public = assemble_http(config, None, store, environ={"INKPOST_PUBLIC_URL": PUBLIC})
    app = build_mcp_app(server, public_url=public, json_response=True, stateless_http=True)
    with TestClient(app, base_url=PUBLIC, client=("127.0.0.1", 50000)) as client:
        created = client.post("/register", json=GROK_BOT_DCR)
        assert created.status_code == 201, created.text
        echoed = created.json()
        assert echoed["redirect_uris"] == GROK_BOT_DCR["redirect_uris"]
        assert "client_secret" not in echoed
        for field in ("logo_uri", "jwks", "jwks_uri"):
            assert echoed.get(field) is None

        signed = client.post(
            "/register",
            json={
                **GROK_BOT_DCR,
                "jwks_uri": "https://cursor.com/jwks.json",
                "jwks": {"keys": [{"kty": "oct", "k": "AAAA"}]},
            },
        )
        assert signed.status_code == 201, signed.text

        saved = json.loads((tmp_path / "oauth.json").read_text(encoding="utf-8"))
        assert len(saved["clients"]) == 2
        for row in saved["clients"]:
            for field in ("logo_uri", "jwks", "jwks_uri", "client_ip_ranges_uri"):
                assert field not in row
        raw = (tmp_path / "oauth.json").read_text(encoding="utf-8")
        assert "cursorlogomcpv3" not in raw
        assert "jwks.json" not in raw

        client_id = echoed["client_id"]
        verifier, challenge = _pkce()
        callback = "https://www.cursor.com/bot/mcp/oauth/callback"
        start = client.get(
            "/authorize",
            params=_authorize_params(client_id, challenge, callback),
            follow_redirects=False,
        )
        consent = urlsplit(start.headers["location"])
        page = client.get(f"{consent.path}?{consent.query}")
        assert page.status_code == 200
        assert "Cursor" in page.text
        assert "cursorlogomcpv3" not in page.text
        agreed = client.post(
            "/oauth/consent",
            data={
                "csrf": _input(page.text, "csrf"),
                "txn": parse_qs(consent.query)["txn"][0],
                "decision": "allow",
                "password": "correct-horse",
            },
            follow_redirects=False,
        )
        assert agreed.status_code == 200
        returned = urlsplit(_return_url(agreed.text))
        assert f"{returned.scheme}://{returned.netloc}{returned.path}" == callback
        issued = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": parse_qs(returned.query)["code"][0],
                "redirect_uri": callback,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": RESOURCE,
            },
        )
        assert issued.status_code == 200, issued.text
        status, _body = _initialize(client, issued.json()["access_token"])
        assert status == 200

        caplog.clear()
        refused = client.post(
            "/register",
            json={**GROK_BOT_DCR, "client_name": "secret-looking-name", "scope": "openid"},
        )
        assert refused.status_code == 400
        assert "oauth registration rejected from 127.0.0.1: 400 invalid_client_metadata" in (
            caplog.text
        )
        assert "Requested scopes are not valid: openid" in caplog.text
        assert "secret-looking-name" not in caplog.text
        caplog.clear()
        public_only = client.post(
            "/register", json={**GROK_BOT_DCR, "token_endpoint_auth_method": "client_secret_post"}
        )
        assert public_only.status_code == 400
        assert "only public clients" in caplog.text
        assert "cursor.com/bot" not in caplog.text


def _config(tmp_path: Path) -> AppConfig:
    return AppConfig(accounts=(), features=Features(), allowed_dir=tmp_path)


def _pkce() -> tuple[str, str]:
    verifier = "a" * 48
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


def _authorize_params(
    client_id: str, challenge: str, redirect_uri: str, state: str = "state-1"
) -> dict[str, str]:
    return {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": "mail",
        "resource": RESOURCE,
    }


def _return_url(page: str) -> str:
    match = re.search(r'http-equiv="refresh" content="0;url=([^"]+)"', page)
    assert match is not None
    return html.unescape(match.group(1))


def _input(page: str, name: str) -> str:
    match = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert match is not None
    return match.group(1)


def _csrf(page: str) -> str:
    match = re.search(r"name='csrf' value='([^']+)'", page)
    assert match is not None
    return match.group(1)


def _host_status(client: TestClient, app, host: bytes, token: str) -> int:
    async def once() -> int:
        messages: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/mcp",
            "raw_path": b"/mcp",
            "query_string": b"",
            "headers": [
                (b"host", host),
                (b"content-type", b"application/json"),
                (b"accept", b"application/json, text/event-stream"),
                (b"authorization", b"Bearer " + token.encode()),
            ],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
        }
        await app(scope, receive, send)
        started = (item for item in messages if item["type"] == "http.response.start")
        return next(started)["status"]

    return client.portal.call(once)


def _initialize(client: TestClient, token: str) -> tuple[int, bytes]:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "inkpost-test", "version": "0"},
        },
    }
    response = client.post(
        "/mcp",
        headers={
            "authorization": f"Bearer {token}",
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
        },
        content=json.dumps(payload),
    )
    return response.status_code, response.content


class _Console:
    def __init__(self, app: ConsoleApp) -> None:
        self.app = app
        self.cookie = ""

    def request(self, method: str, path: str, form: dict[str, str] | None = None):
        headers = {"cookie": self.cookie} if self.cookie else {}
        body = b""
        if form is not None:
            import urllib.parse

            body = urllib.parse.urlencode(form).encode()
        response = self.app.handle(
            method=method,
            target=path,
            headers=headers,
            body=body,
            client_ip="127.0.0.1",
        )
        for key, value in response.headers:
            if key.lower() == "set-cookie":
                self.cookie = value.split(";", 1)[0]
        return response

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, form: dict[str, str]):
        return self.request("POST", path, form)

    def follow(self, response):
        if response.status != 303:
            return response
        location = next(value for key, value in response.headers if key.lower() == "location")
        return self.get(location)

    def text(self, response) -> str:
        return response.body.decode()
