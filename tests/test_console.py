import http.client
import inspect
import logging
import re
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from inkpost.console import ConsoleApp, client_is_private
from inkpost.console_pages import render_home, render_oauth_consent, render_oauth_return
from inkpost.errors import AuthFailed, ConfigError
from inkpost.probe import probe_account
from inkpost.throttle import LOGIN_LIMIT
from inkpost.vault import DataStore, build_account_record
from tests.fakes import FakeImap, FakeSmtp


def _csrf(page: str) -> str:
    match = re.search(r"name='csrf' value='([^']+)'", page)
    assert match is not None
    return match.group(1)


class Client:
    def __init__(self, app: ConsoleApp, ip: str = "127.0.0.1") -> None:
        self.app = app
        self.ip = ip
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
            client_ip=self.ip,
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


def test_private_address_check() -> None:
    assert client_is_private("127.0.0.1")
    assert client_is_private("::1")
    assert client_is_private("10.1.2.3")
    assert client_is_private("172.16.5.5")
    assert client_is_private("192.168.1.20")
    assert client_is_private("::ffff:192.168.1.9")
    assert not client_is_private("8.8.8.8")
    assert not client_is_private("::ffff:8.8.8.8")
    assert not client_is_private("not-an-ip")


def test_console_refuses_public_source_addresses(tmp_path: Path) -> None:
    app = ConsoleApp(DataStore.open(tmp_path))
    public = Client(app, ip="8.8.8.8")
    denied = public.get("/")
    assert denied.status == 403
    assert "局域网" in denied.body.decode()
    allowed = Client(app, ip="192.168.1.20").get("/")
    assert allowed.status == 303
    opened = ConsoleApp(DataStore.open(tmp_path / "public"), allow_public=True)
    assert Client(opened, ip="8.8.8.8").get("/").status == 303


def test_setup_login_csrf_and_rate_limit(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="inkpost.console")
    app = ConsoleApp(DataStore.open(tmp_path))
    assert app.setup_code
    assert app.setup_code in caplog.text
    client = Client(app)
    first = client.follow(client.get("/"))
    assert first.status == 200
    page = client.text(first)
    assert "设置管理员口令" in page
    assert app.setup_code not in page
    cookie = next(value for key, value in first.headers if key.lower() == "set-cookie")
    attributes = cookie.split(";", 1)[1]
    assert "HttpOnly" in attributes
    assert "SameSite=Lax" in attributes
    assert "Secure" not in attributes

    setup = {"setup_code": app.setup_code or "", "csrf": _csrf(client.text(first))}
    wrong_code = client.post(
        "/setup",
        {
            **setup,
            "setup_code": "not-the-setup-code",
            "password": "correct-horse",
            "confirm": "correct-horse",
        },
    )
    assert wrong_code.status == 400
    assert "设置码不正确" in client.text(wrong_code)
    assert "not-the-setup-code" not in client.text(wrong_code)
    assert app.setup_code not in client.text(wrong_code)
    assert not app._store.admin_is_set()
    mismatch = client.post(
        "/setup",
        {**setup, "password": "correct-horse", "confirm": "other-horse"},
    )
    assert mismatch.status == 400
    assert not app._store.admin_is_set()

    missing = client.post("/setup", {"password": "correct-horse", "confirm": "correct-horse"})
    assert missing.status == 403
    assert not app._store.admin_is_set()

    saved = client.follow(
        client.post(
            "/setup",
            {
                "csrf": _csrf(client.text(mismatch)),
                "setup_code": app.setup_code or "",
                "password": "correct-horse",
                "confirm": "correct-horse",
            },
        )
    )
    assert saved.status == 200
    assert "还没有账号" in client.text(saved)
    assert client.text(saved).count("加好邮箱后，到") == 1
    assert "correct-horse" not in client.text(saved)
    assert "correct-horse" not in (tmp_path / "admin.json").read_text(encoding="utf-8")

    logged_out = Client(app)
    login = logged_out.follow(logged_out.get("/login"))
    bad_csrf = logged_out.post("/login", {"password": "correct-horse"})
    assert bad_csrf.status == 403
    wrong = logged_out.post("/login", {"csrf": _csrf(client.text(login)), "password": "nope-nope"})
    assert wrong.status == 401
    for _ in range(4):
        logged_out.post("/login", {"csrf": _csrf(client.text(wrong)), "password": "nope-nope"})
    blocked = logged_out.post(
        "/login",
        {"csrf": _csrf(client.text(wrong)), "password": "correct-horse"},
    )
    assert blocked.status == 429

    fresh = Client(app, ip="10.0.0.8")
    page = fresh.follow(fresh.get("/login"))
    home = fresh.follow(
        fresh.post("/login", {"csrf": _csrf(client.text(page)), "password": "correct-horse"})
    )
    assert home.status == 200
    assert "账号" in client.text(home)


def test_save_requires_a_successful_fake_login_and_hides_the_code(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    imap = FakeImap()
    smtp = FakeSmtp()
    seen: dict[str, str] = {}

    def remember_imap(username: str, password: str) -> None:
        seen["imap"] = password
        FakeImap.login(imap, username, password)

    def remember_smtp(username: str, password: str) -> None:
        seen["smtp"] = password
        FakeSmtp.login(smtp, username, password)

    imap.login = remember_imap  # type: ignore[method-assign]
    smtp.login = remember_smtp  # type: ignore[method-assign]

    def probe(account, password, **kwargs):
        probe_account(
            account,
            password,
            imap_factory=lambda _account: imap,
            smtp_factory=lambda _account: smtp,
        )

    app = ConsoleApp(store, probe=probe)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    form = client.get("/accounts/new")
    assert form.status == 200
    page = client.text(form)
    assert "微软邮箱（Outlook）登录还没做好，暂时不能添加。" in page
    assert "登录微软" not in page
    assert "Sign in with Microsoft" not in page
    assert " disabled>" not in page
    assert "login.microsoftonline.com" not in page
    assert "https://mail.126.com/" in page
    assert "https://mail.qq.com/" in page
    assert "<details class='guide' data-guide='126' open>" in page
    assert "邮箱地址" in page
    assert 'placeholder="yourname@126.com"' in page
    assert "不是登录密码" in page
    assert 'id="advanced" hidden' in page
    assert "发信功能未开启" in page
    assert "只读" in page
    assert "只能搜索、阅读" in page
    assert "可存草稿" in page
    assert "不能发信" in page
    assert "Address" not in page
    assert "name='account_id'" not in page

    imap.login_error = "LOGIN failed for hidden-auth-code"
    rejected = client.post(
        "/accounts",
        {
            "csrf": _csrf(page),
            "provider": "126",
            "address": "you@126.com",
            "mode": "draft",
            "authorization_code": "hidden-auth-code",
        },
    )
    assert rejected.status == 400
    rejected_page = client.text(rejected)
    assert "hidden-auth-code" not in rejected_page
    assert "开启 IMAP/SMTP" in rejected_page
    assert "技术详情" in rejected_page
    assert "LOGIN failed" in rejected_page
    assert store.record("126") is None
    assert "hidden-auth-code" not in caplog.text

    imap.login_error = None
    created = client.follow(
        client.post(
            "/accounts",
            {
                "csrf": _csrf(client.text(rejected)),
                "provider": "126",
                "address": "you@126.com",
                "mode": "draft",
                "authorization_code": "hidden-auth-code",
            },
        )
    )
    assert created.status == 200
    assert seen == {"imap": "hidden-auth-code", "smtp": "hidden-auth-code"}
    assert any(call[0] == "ID" for call in imap.calls)
    assert store.get_secret("126") == "hidden-auth-code"
    assert "可存草稿" in client.text(created)
    assert '加好邮箱后，到 <a href="/tokens">访问令牌</a>' in client.text(created)
    assert client.text(created).count("加好邮箱后，到") == 1
    assert "不要反代控制台" not in client.text(created)
    assert "hidden-auth-code" not in client.text(created)
    tokens_page = client.text(client.get("/tokens"))
    assert "http://127.0.0.1:8000/mcp" in tokens_page
    assert "（例如 Grok）" in tokens_page
    assert "地址填上面这个（注意是 MCP 的端口，不是控制台的端口）" in tokens_page
    assert "完整令牌只显示一次" in tokens_page
    assert "不要反代控制台" in tokens_page
    assert "data-copy" in tokens_page
    assert "hidden-auth-code" not in tokens_page
    assert "hidden-auth-code" not in (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert b"hidden-auth-code" not in (tmp_path / "secrets.enc").read_bytes()
    edit = client.get("/accounts/126/edit")
    assert "hidden-auth-code" not in client.text(edit)
    assert "微软邮箱（Outlook）登录还没做好" not in client.text(edit)
    assert "<details class='guide' data-guide='126'>" in client.text(edit)
    assert "<details class='guide' data-guide='126' open" not in client.text(edit)
    assert 'type="password"' in client.text(edit)
    outlook = client.post(
        "/accounts",
        {
            "csrf": _csrf(client.text(edit)),
            "provider": "outlook",
            "address": "you@outlook.com",
            "mode": "readonly",
            "authorization_code": "should-not-save",
        },
    )
    assert outlook.status == 400
    assert store.record("ms") is None
    assert "should-not-save" not in client.text(outlook)


def test_retest_failure_marks_the_row_red(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    record = build_account_record(
        account_id="box",
        provider="qq",
        address="you@qq.com",
        mode="readonly",
    )
    store.save_account(record, "hidden-auth-code")

    def probe(account, password, **kwargs):
        raise AuthFailed(f"rejected {password}")

    app = ConsoleApp(store, probe=probe)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    home = client.get("/")
    token = _csrf(client.text(home))
    failed = client.follow(client.post("/accounts/box/retest", {"csrf": token}))
    body = client.text(failed)
    assert "class='is-failed'" in body
    assert "授权失败" in body
    assert "hidden-auth-code" not in body
    assert "hidden-auth-code" not in caplog.text
    assert store.record("box").status == "auth_failed"
    assert store.get_secret("box") == "hidden-auth-code"


def test_mode_change_does_not_probe_or_echo_the_code(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    store.save_account(
        build_account_record(
            account_id="box", provider="qq", address="you@qq.com", mode="readonly"
        ),
        "hidden-auth-code",
    )
    called = False

    def probe(account, password, **kwargs):
        nonlocal called
        called = True

    app = ConsoleApp(store, probe=probe)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    edit = client.text(client.get("/accounts/box/edit"))
    assert "hidden-auth-code" not in edit
    client.follow(
        client.post(
            "/accounts/box",
            {"csrf": _csrf(edit), "provider": "qq", "address": "you@qq.com", "mode": "full"},
        )
    )
    assert not called
    assert store.record("box").mode == "full"
    assert store.get_secret("box") == "hidden-auth-code"


def test_token_is_shown_once(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    tokens_before = client.text(client.get("/tokens"))
    create_resp = client.post(
        "/tokens",
        {"csrf": _csrf(tokens_before), "label": "Grok <img src=x onerror=1>"},
    )
    assert create_resp.status == 303
    assert dict(create_resp.headers)["Location"] == "/tokens"
    shown = client.follow(create_resp)
    body = client.text(shown)
    assert "Grok &lt;img src=x onerror=1&gt;" in body
    assert "<img src=x" not in body
    info = store.tokens()[0]
    assert f'<time datetime="{info.created}">{info.created}</time>' in body
    reveal = body.split("class='reveal'", 1)[1]
    codes = re.findall(r"<code>(.*?)</code>", reveal)
    token = next(item for item in codes if item.startswith("ink_"))
    assert token.startswith(info.prefix)
    assert store.authenticate_token(token).id == info.id
    assert token not in (tmp_path / "tokens.json").read_text(encoding="utf-8")
    again = client.text(client.get("/tokens"))
    assert token not in again
    assert info.prefix in again
    confirm_revoke = client.text(client.get(f"/tokens/{info.id}/revoke"))
    assert "Grok &lt;img src=x onerror=1&gt;" in confirm_revoke
    assert "<img src=x" not in confirm_revoke
    revoke_resp = client.post(f"/tokens/{info.id}/revoke", {"csrf": _csrf(again)})
    assert revoke_resp.status == 303
    assert dict(revoke_resp.headers)["Location"] == "/tokens"
    revoked = client.follow(revoke_resp)
    assert store.authenticate_token(token) is None
    assert "已吊销" in client.text(revoked)
    assert info.prefix not in client.text(revoked)


def test_delete_and_revoke_ask_before_they_change_anything(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    store.save_account(
        build_account_record(account_id="qq", provider="qq", address="you@qq.com", mode="readonly"),
        "hidden-auth-code",
    )
    _info, token = store.issue_token("家里的助手")
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    confirm = client.get("/accounts/qq/delete")
    assert confirm.status == 200
    body = client.text(confirm)
    assert "确定删除" in body
    assert "you@qq.com" in body
    assert 'class="danger"' in body or "class='danger'" in body
    assert 'href="/"' in body
    assert store.record("qq") is not None
    gone = client.follow(client.post("/accounts/qq/delete", {"csrf": _csrf(body)}))
    assert gone.status == 200
    assert store.record("qq") is None
    with pytest.raises(ConfigError):
        store.get_secret("qq")
    revoke_page = client.text(client.get(f"/tokens/{_info.id}/revoke"))
    assert "确定吊销" in revoke_page
    assert "家里的助手" in revoke_page
    assert 'href="/tokens"' in revoke_page
    assert store.authenticate_token(token) is not None
    client.follow(client.post(f"/tokens/{_info.id}/revoke", {"csrf": _csrf(revoke_page)}))
    assert store.authenticate_token(token) is None


def test_login_cookie_over_the_http_adapter(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None)
    server = app.make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/login", timeout=5) as response:
            body = response.read().decode()
            cookie = response.headers["Set-Cookie"]
        assert response.status == 200
        assert "HttpOnly" in cookie
        assert "SameSite=Lax" in cookie
        assert "<h1>登录</h1>" in body
    finally:
        server.shutdown()
        server.server_close()


def test_login_rate_limit_holds_for_25_concurrent_attempts(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None)
    client = Client(app)
    login = client.follow(client.get("/login"))
    body = urllib.parse.urlencode(
        {"csrf": _csrf(client.text(login)), "password": "wrong-password"}
    ).encode()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Cookie": client.cookie,
        "Content-Length": str(len(body)),
    }
    server = app.make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    statuses: list[int] = []
    errors: list[BaseException] = []
    guard = threading.Lock()
    barrier = threading.Barrier(25)

    def attempt() -> None:
        try:
            barrier.wait(timeout=5)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/login", body, headers)
            response = conn.getresponse()
            status = response.status
            response.read()
            conn.close()
            with guard:
                statuses.append(status)
        except BaseException as exc:
            with guard:
                errors.append(exc)

    workers = [threading.Thread(target=attempt) for _ in range(25)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
        assert not errors
        assert len(statuses) == 25
        assert statuses.count(401) <= LOGIN_LIMIT
        assert set(statuses) <= {401, 429}
    finally:
        server.shutdown()
        server.server_close()


def test_bad_replacement_code_keeps_a_working_account_green(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("correct-horse")
    store.save_account(
        build_account_record(
            account_id="box", provider="qq", address="you@qq.com", mode="readonly"
        ),
        "hidden-auth-code",
    )

    def probe(account, password, **kwargs):
        if password == "new-auth-code":
            raise AuthFailed("rejected new-auth-code")

    app = ConsoleApp(store, probe=probe)
    client = Client(app)
    login = client.follow(client.get("/login"))
    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    edit = client.text(client.get("/accounts/box/edit"))
    failed = client.post(
        "/accounts/box",
        {
            "csrf": _csrf(edit),
            "provider": "qq",
            "address": "you@qq.com",
            "mode": "readonly",
            "authorization_code": "new-auth-code",
        },
    )
    assert failed.status == 400
    assert "new-auth-code" not in client.text(failed)
    assert store.record("box").status == "ok"
    assert store.get_secret("box") == "hidden-auth-code"
    home = client.text(client.get("/"))
    assert "class='is-failed'" not in home
    assert "授权失败" not in home


def test_tokens_and_oauth_clients_require_login_and_gate_sidebar(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None)
    anon = Client(app)
    for path in ("/tokens", "/oauth-clients"):
        res = anon.get(path)
        assert res.status == 303
        assert dict(res.headers)["Location"] == "/setup"

    store.set_admin_password("correct-horse")
    logged_out = Client(app)
    for path in ("/tokens", "/oauth-clients"):
        res = logged_out.get(path)
        assert res.status == 303
        assert dict(res.headers)["Location"] == "/login"

    client = Client(app)
    login = client.follow(client.get("/login"))
    home = client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    home_html = client.text(home)
    assert 'href="/tokens"' in home_html
    assert 'href="/oauth-clients"' not in home_html

    oauth_off = client.get("/oauth-clients")
    assert oauth_off.status == 200
    assert "OAuth 未开启" in client.text(oauth_off)

    enabled_app = ConsoleApp(store, probe=lambda *args, **kwargs: None, oauth_enabled=True)
    enabled_client = Client(enabled_app)
    login_on = enabled_client.follow(enabled_client.get("/login"))
    home_on = enabled_client.follow(
        enabled_client.post(
            "/login",
            {"csrf": _csrf(enabled_client.text(login_on)), "password": "correct-horse"},
        )
    )
    assert 'href="/oauth-clients"' in enabled_client.text(home_on)
    oauth_on = enabled_client.get("/oauth-clients")
    assert oauth_on.status == 200
    assert "还没有通过 OAuth 授权的客户端。" in enabled_client.text(oauth_on)


def test_csp_header_unchanged_and_shared_theme_features(tmp_path: Path) -> None:
    expected_csp = (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "script-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"
    )
    store = DataStore.open(tmp_path)
    app = ConsoleApp(store, probe=lambda *args, **kwargs: None, oauth_enabled=True)
    client = Client(app)

    setup = client.get("/setup")
    assert setup.status == 200
    assert dict(setup.headers)["Content-Security-Policy"] == expected_csp

    store.set_admin_password("correct-horse")
    login = client.get("/login")
    assert login.status == 200
    assert dict(login.headers)["Content-Security-Policy"] == expected_csp

    client.follow(
        client.post("/login", {"csrf": _csrf(client.text(login)), "password": "correct-horse"})
    )
    for path in ("/", "/tokens", "/oauth-clients", "/accounts/new"):
        response = client.get(path)
        assert response.status == 200
        assert dict(response.headers)["Content-Security-Policy"] == expected_csp
        html_text = client.text(response)
        assert "data:image" not in html_text
        assert "<script src=" not in html_text
        assert "<link " not in html_text
        assert "prefers-color-scheme: dark" in html_text
        assert "max-width: 760px" in html_text
        assert "navigator.clipboard" in html_text
        assert 'execCommand("copy")' in html_text
        assert "已选中，请按 ⌘C / Ctrl+C" in html_text
        assert "已复制" in html_text
        assert "user-select: all" in html_text
        assert "--segment-active:" in html_text
        assert "th:last-child" in html_text
        assert "time[datetime]" in html_text
        assert 'document.documentElement.classList.add("js")' in html_text
        assert "html.js .sidebar-nav:not(.is-open)" in html_text
        assert "sidebar-inner" in html_text
        assert "nav-chevron" in html_text
        assert "button.nav-toggle" in html_text
        assert "button.nav-link" in html_text
        assert "body::before" in html_text

    home_params = set(inspect.signature(render_home).parameters)
    assert home_params.isdisjoint({"tokens", "reveal", "mcp_url", "oauth_clients"})

    consent_html = render_oauth_consent(
        csrf="c",
        txn="t",
        client_name="Cursor",
        redirect_uri="http://localhost:8787/cb",
        needs_password=True,
    )
    assert "auth-card" in consent_html
    assert "邮箱 MCP 授权" in consent_html
    assert "邮箱控制台" not in consent_html
    assert "prefers-color-scheme: dark" in consent_html
    assert "<script" not in consent_html

    return_html = render_oauth_return(redirect_uri="http://localhost:8787/cb?code=1")
    assert "auth-card" in return_html
    assert "邮箱 MCP 授权" in return_html
    assert "邮箱控制台" not in return_html
    assert 'http-equiv="refresh"' in return_html
    assert "<script" not in return_html
