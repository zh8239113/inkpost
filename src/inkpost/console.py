"""LAN account console. Sessions stay in memory; secrets stay in the vault."""

from __future__ import annotations

import datetime
import ipaddress
import logging
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from inkpost.config import Account
from inkpost.console_pages import (
    render_account_form,
    render_confirm,
    render_home,
    render_login,
    render_oauth_clients_page,
    render_setup,
    render_tokens,
)
from inkpost.errors import AuthFailed, InkpostError, MailError, ProbeExplanation, ValidationError
from inkpost.oauth import OAuthStore
from inkpost.probe import probe_account
from inkpost.safety import reject_header_injection, scrub
from inkpost.throttle import throttle_for
from inkpost.vault import AccountRecord, DataStore, allocate_account_id, build_account_record

_log = logging.getLogger("inkpost.console")

SESSION_TTL = 12 * 60 * 60
_MAX_BODY = 65_536


@dataclass
class Session:
    csrf: str
    admin: bool
    created: float
    flashes: list[tuple[str, str]] = field(default_factory=list)
    reveal: str | None = None


@dataclass
class WebResponse:
    status: int
    body: bytes
    headers: list[tuple[str, str]]


def client_is_private(ip: str) -> bool:
    """True for loopback, RFC1918/ULA, and link-local addresses."""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


class ConsoleApp:
    def __init__(
        self,
        store: DataStore,
        *,
        probe: Callable[..., None] | None = None,
        reserved_ids: Callable[[], set[str]] | None = None,
        reserved_accounts: Callable[[], tuple[Account, ...]] | None = None,
        allow_public: bool = False,
        send_email: bool = False,
        mcp_host: str = "127.0.0.1",
        mcp_port: int = 8000,
        oauth_enabled: bool | None = None,
    ) -> None:
        self._store = store
        self._probe = probe or probe_account
        self._reserved = reserved_ids or (lambda: set())
        self._reserved_accounts = reserved_accounts or (lambda: ())
        self._send_email = send_email
        self._mcp_host = mcp_host
        self._mcp_port = mcp_port
        self._oauth_enabled = oauth_enabled
        self.allow_public = allow_public
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()
        self._throttle = throttle_for(store.directory)
        self._oauth = OAuthStore(store.directory)
        self._setup_code: str | None = None
        if not store.admin_is_set():
            self._setup_code = secrets.token_urlsafe(16)
            _log.warning("one-time setup code: %s", self._setup_code)

    @property
    def setup_code(self) -> str | None:
        """One-time code for /setup. Printed to the server log, never to HTML."""
        return self._setup_code

    def handle(
        self,
        *,
        method: str,
        target: str,
        headers: Mapping[str, str],
        body: bytes,
        client_ip: str,
    ) -> WebResponse:
        if not self.allow_public and not client_is_private(client_ip):
            return self._text(403, "控制台只接受局域网访问。\n")
        verb = method.upper()
        if verb not in {"GET", "POST"}:
            return self._text(405, "不支持这个操作。\n")
        if len(body) > _MAX_BODY:
            return self._text(413, "提交内容太大。\n")
        path = urllib.parse.urlsplit(target).path or "/"
        parts = [urllib.parse.unquote(piece) for piece in path.split("/") if piece]
        if any(piece in {".", ".."} for piece in parts):
            return self._text(404, "找不到这一项。\n")
        sid, session = self._session_from(headers)
        try:
            if verb == "GET":
                return self._get(path, parts, sid, session, headers)
            form = _form(body)
            return self._post(path, parts, form, sid, session, client_ip)
        except InkpostError as exc:
            return self._text(400, _zh(scrub(exc.message, [])) + "\n")

    def make_server(self, host: str, port: int) -> ThreadingHTTPServer:
        app = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "inkpost"
            sys_version = ""

            def do_GET(self) -> None:  # noqa: N802
                self._go()

            def do_POST(self) -> None:  # noqa: N802
                self._go()

            timeout = 30

            def _go(self) -> None:
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    length = -1
                if length < 0 or length > _MAX_BODY:
                    self.send_error(400 if length < 0 else 413)
                    return
                payload = self.rfile.read(length) if length else b""
                lowered = {key.lower(): value for key, value in self.headers.items()}
                response = app.handle(
                    method=self.command,
                    target=self.path,
                    headers=lowered,
                    body=payload,
                    client_ip=self.client_address[0],
                )
                self.send_response(response.status)
                for key, value in response.headers:
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(response.body)

            def log_message(self, fmt: str, *args: object) -> None:
                return

        class _Server(ThreadingHTTPServer):
            request_queue_size = 64
            daemon_threads = True

        server = _Server((host, port), Handler)
        return server

    def serve_in_thread(self, host: str, port: int) -> ThreadingHTTPServer:
        server = self.make_server(host, port)
        thread = threading.Thread(target=server.serve_forever, name="inkpost-console", daemon=True)
        thread.start()
        return server

    def _get(
        self,
        path: str,
        parts: list[str],
        sid: str | None,
        session: Session | None,
        headers: Mapping[str, str],
    ) -> WebResponse:
        if not self._store.admin_is_set():
            if path != "/setup":
                return self._redirect("/setup", sid)
            sid, session, fresh = self._ensure(sid, session)
            return self._html(
                200, render_setup(csrf=session.csrf, error=None), sid if fresh else None
            )
        if path == "/setup":
            return self._redirect("/login", sid)
        if path == "/login":
            sid, session, fresh = self._ensure(sid, session)
            return self._html(
                200, render_login(csrf=session.csrf, error=None), sid if fresh else None
            )
        if session is None or not session.admin:
            return self._redirect("/login", sid)
        if path == "/":
            return self._home(session)
        if path == "/tokens":
            return self._tokens_page(session, headers)
        if path == "/oauth-clients":
            return self._oauth_clients_page(session)
        if path == "/accounts/new":
            return self._html(200, self._blank_form(session, error=None), None)
        if len(parts) == 3 and parts[0] == "accounts" and parts[2] == "edit":
            record = self._existing(parts[1])
            if record is None:
                return self._text(404, "找不到这个账号。\n")
            return self._html(200, self._edit_form(session, record, error=None), None)
        if len(parts) == 3 and parts[0] == "accounts" and parts[2] == "delete":
            return self._confirm_delete(parts[1], session)
        if len(parts) == 3 and parts[0] == "tokens" and parts[2] == "revoke":
            return self._confirm_revoke(parts[1], session)
        if len(parts) == 3 and parts[0] == "oauth-clients" and parts[2] == "revoke":
            return self._confirm_revoke_client(parts[1], session)
        return self._text(404, "找不到这一项。\n")

    def _post(
        self,
        path: str,
        parts: list[str],
        form: dict[str, str],
        sid: str | None,
        session: Session | None,
        client_ip: str,
    ) -> WebResponse:
        if path == "/setup":
            return self._setup(form, sid, session, client_ip)
        if path == "/login":
            return self._login(form, sid, session, client_ip)
        if not self._csrf(session, form):
            return self._text(403, "提交已过期，请刷新页面后重试。\n")
        assert session is not None
        if not session.admin:
            return self._redirect("/login", sid)
        if path == "/logout":
            self._drop_session(sid)
            return self._redirect("/login", clear_cookie=True)
        if path == "/accounts":
            return self._create(form, session, sid)
        if path == "/tokens":
            return self._create_token(form, session, sid)
        if len(parts) == 2 and parts[0] == "accounts":
            return self._update(parts[1], form, session, sid)
        if len(parts) == 3 and parts[0] == "accounts" and parts[2] == "delete":
            return self._delete(parts[1], session, sid)
        if len(parts) == 3 and parts[0] == "accounts" and parts[2] == "retest":
            return self._retest(parts[1], session, sid)
        if len(parts) == 3 and parts[0] == "tokens" and parts[2] == "revoke":
            return self._revoke(parts[1], session, sid)
        if len(parts) == 3 and parts[0] == "oauth-clients" and parts[2] == "revoke":
            return self._revoke_client(parts[1], session, sid)
        return self._text(404, "not found\n")

    def _setup(
        self,
        form: dict[str, str],
        sid: str | None,
        session: Session | None,
        client_ip: str,
    ) -> WebResponse:
        if self._store.admin_is_set():
            return self._redirect("/login", sid)
        if not self._csrf(session, form):
            return self._text(403, "cross-site request blocked\n")
        assert session is not None
        if not self._reserve_attempt(client_ip):
            return self._text(429, "尝试次数太多，请 10 分钟后再试。\n")
        if not self._setup_code_ok(form.get("setup_code", "")):
            _log.info("admin setup rejected from %s", client_ip)
            return self._html(
                400,
                render_setup(csrf=session.csrf, error="设置码不正确"),
                None,
            )
        password = form.get("password", "")
        confirm = form.get("confirm", "")
        error = _password_problem(password, confirm)
        if error:
            _log.info("admin setup rejected from %s", client_ip)
            return self._html(400, render_setup(csrf=session.csrf, error=error), None)
        with self._throttle.slot():
            self._store.set_admin_password(password)
        self._clear_failures(client_ip)
        self._setup_code = None
        self._drop_session(sid)
        new_id, new_session, _fresh = self._ensure(None, None, admin=True)
        new_session.flashes.append(("ok", "口令已保存"))
        return self._redirect("/", new_id)

    def _login(
        self,
        form: dict[str, str],
        sid: str | None,
        session: Session | None,
        client_ip: str,
    ) -> WebResponse:
        if not self._store.admin_is_set():
            return self._redirect("/setup", sid)
        if not self._csrf(session, form):
            return self._text(403, "提交已过期，请刷新页面后重试。\n")
        assert session is not None
        if not self._reserve_attempt(client_ip):
            return self._text(429, "尝试次数太多，请 10 分钟后再试。\n")
        password = form.get("password", "")
        with self._throttle.slot():
            ok = self._store.admin_password_ok(password)
        if not ok:
            _log.info("admin login failed from %s", client_ip)
            return self._html(
                401,
                render_login(csrf=session.csrf, error="口令不正确"),
                None,
            )
        self._clear_failures(client_ip)
        self._drop_session(sid)
        new_id, _new_session, _fresh = self._ensure(None, None, admin=True)
        return self._redirect("/", new_id)

    def _oauth_is_enabled(self) -> bool:
        if self._oauth_enabled is not None:
            return self._oauth_enabled
        return bool(self._oauth.clients()) or (self._store.directory / "oauth.json").is_file()

    def _home(self, session: Session) -> WebResponse:
        flashes = list(session.flashes)
        session.flashes.clear()
        page = render_home(
            csrf=session.csrf,
            accounts=self._store.records(),
            flashes=flashes,
            send_email=self._send_email,
            oauth_enabled=self._oauth_is_enabled(),
        )
        return self._html(200, page, None)

    def _tokens_page(self, session: Session, headers: Mapping[str, str]) -> WebResponse:
        flashes = list(session.flashes)
        reveal = session.reveal
        session.flashes.clear()
        session.reveal = None
        page = render_tokens(
            csrf=session.csrf,
            tokens=self._store.tokens(),
            flashes=flashes,
            reveal=reveal,
            mcp_url=self._mcp_url(headers),
            oauth_enabled=self._oauth_is_enabled(),
        )
        return self._html(200, page, None)

    def _oauth_clients_page(self, session: Session) -> WebResponse:
        flashes = list(session.flashes)
        session.flashes.clear()
        page = render_oauth_clients_page(
            csrf=session.csrf,
            oauth_clients=self._oauth_rows(),
            flashes=flashes,
            oauth_enabled=self._oauth_is_enabled(),
        )
        return self._html(200, page, None)

    def _mcp_url(self, headers: Mapping[str, str]) -> str:
        host = self._mcp_host
        if host in {"0.0.0.0", "::", ""}:
            raw = headers.get("host", "")
            name = raw.split(":")[0].strip("[]")
            host = name if name and name not in {"0.0.0.0", "::"} else "这台机器的局域网IP"
        return f"http://{host}:{self._mcp_port}/mcp"

    def _confirm_delete(self, account_id: str, session: Session) -> WebResponse:
        record = self._existing(account_id)
        if record is None:
            return self._text(404, "找不到这个账号。\n")
        page = render_confirm(
            csrf=session.csrf,
            title="删除账号",
            message=(
                f"确定删除 {record.address} 吗？保存的授权码会一起删掉，"
                "AI 助手将不能再访问这个邮箱。邮箱里的邮件不受影响。"
            ),
            action=f"/accounts/{record.id}/delete",
            confirm_label="确定删除",
            cancel_href="/",
        )
        return self._html(200, page, None)

    def _confirm_revoke(self, token_id: str, session: Session) -> WebResponse:
        match = next((item for item in self._store.tokens() if item.id == token_id), None)
        if match is None:
            return self._text(404, "找不到这个令牌。\n")
        page = render_confirm(
            csrf=session.csrf,
            title="吊销令牌",
            message=(
                f"确定吊销「{match.label}」吗？正在用这个令牌的 AI 助手会立刻断开，"
                "需要重新生成令牌再填一次。"
            ),
            action=f"/tokens/{match.id}/revoke",
            confirm_label="确定吊销",
            cancel_href="/tokens",
        )
        return self._html(200, page, None)

    def _confirm_revoke_client(self, client_id: str, session: Session) -> WebResponse:
        match = next((item for item in self._oauth.clients() if item.client_id == client_id), None)
        if match is None:
            return self._text(404, "找不到这个客户端。\n")
        page = render_confirm(
            csrf=session.csrf,
            title="吊销客户端",
            message=(
                f"确定吊销「{match.name}」吗？它的访问令牌和刷新令牌会立刻失效，"
                "需要重新授权才能再连接。"
            ),
            action=f"/oauth-clients/{match.client_id}/revoke",
            confirm_label="确定吊销",
            cancel_href="/oauth-clients",
        )
        return self._html(200, page, None)

    def _revoke_client(self, client_id: str, session: Session, sid: str | None) -> WebResponse:
        if not self._oauth.revoke_client(client_id):
            return self._text(404, "找不到这个客户端。\n")
        session.flashes.append(("ok", "客户端已吊销"))
        return self._redirect("/oauth-clients", sid)

    def _oauth_rows(self) -> tuple[tuple[str, str, str, str], ...]:
        return tuple(
            (item.client_id, item.name, _clock(item.registered_at), _clock(item.last_used_at))
            for item in self._oauth.clients()
        )

    def _create(self, form: dict[str, str], session: Session, sid: str | None) -> WebResponse:
        code = form.get("authorization_code", "")
        try:
            account_id = allocate_account_id(
                form.get("provider", ""),
                form.get("address", ""),
                self._taken_ids(),
            )
            owner = self._address_owner(form.get("address", ""))
            if owner:
                raise ValidationError(
                    f"邮箱 {form.get('address', '')} 已经添加过了（编号 {owner}）"
                )
            record = _record_from_form(form, status="ok", account_id=account_id)
            self._ensure_available(record.id, creating=True)
            self._checked_probe(record.to_account(), code)
        except ProbeExplanation as exc:
            if exc.auth_failed:
                _log.info("authorization failed while saving a new account")
            page = self._blank_form(session, error=exc.message, detail=exc.detail, form=form)
            return self._html(400, page, None)
        except InkpostError as exc:
            page = self._blank_form(session, error=_zh(scrub(exc.message, [code])), form=form)
            return self._html(400, page, None)
        self._store.save_account(record, code)
        session.flashes.append(("ok", f"已保存 {record.address}"))
        return self._redirect("/", sid)

    def _update(
        self, account_id: str, form: dict[str, str], session: Session, sid: str | None
    ) -> WebResponse:
        current = self._existing(account_id)
        if current is None:
            return self._text(404, "找不到这个账号。\n")
        code = form.get("authorization_code", "")
        supplied = code.strip() != ""
        try:
            record = _record_from_form(form, status=current.status, account_id=current.id)
            if record.id != current.id:
                raise ValidationError("不能修改编号")
            owner = self._address_owner(record.address, ignore_id=current.id)
            if owner:
                raise ValidationError(f"邮箱 {record.address} 已经添加过了（编号 {owner}）")
            secret = code if supplied else None
            if self._needs_probe(current, record, supplied):
                probe_secret = code if supplied else self._store.get_secret(current.id)
                self._checked_probe(record.to_account(), probe_secret)
                record = _replace_status(record, "ok")
                secret = probe_secret if supplied else None
        except ProbeExplanation as exc:
            if exc.auth_failed and not supplied:
                self._store.set_status(current.id, "auth_failed")
                _log.info("authorization failed for account %s", current.id)
            elif exc.auth_failed:
                _log.info("replacement authorization code was rejected for account %s", current.id)
            page = self._edit_form(
                session, current, error=exc.message, detail=exc.detail, form=form
            )
            return self._html(400, page, None)
        except InkpostError as exc:
            hidden = code if supplied else ""
            page = self._edit_form(
                session, current, error=_zh(scrub(exc.message, [hidden])), form=form
            )
            return self._html(400, page, None)
        self._store.save_account(record, secret if supplied else None)
        session.flashes.append(("ok", f"已更新 {record.address}"))
        return self._redirect("/", sid)

    def _delete(self, account_id: str, session: Session, sid: str | None) -> WebResponse:
        existing = self._existing(account_id)
        if existing is None:
            return self._text(404, "找不到这个账号。\n")
        self._store.delete_account(account_id)
        session.flashes.append(("ok", f"已删除 {existing.address}"))
        return self._redirect("/", sid)

    def _retest(self, account_id: str, session: Session, sid: str | None) -> WebResponse:
        record = self._existing(account_id)
        if record is None:
            return self._text(404, "找不到这个账号。\n")
        try:
            secret = self._store.get_secret(record.id)
            self._checked_probe(record.to_account(), secret)
        except ProbeExplanation as exc:
            if exc.auth_failed:
                self._store.set_status(record.id, "auth_failed")
                _log.info("authorization failed for account %s", record.id)
            session.flashes.append(
                ("error", f"{record.address} 测试失败：{exc.message}", exc.detail)
            )
            return self._redirect("/", sid)
        except InkpostError as exc:
            session.flashes.append(("error", f"{record.address} 测试失败：{_zh(exc.message)}"))
            return self._redirect("/", sid)
        self._store.set_status(record.id, "ok")
        session.flashes.append(("ok", f"{record.address} 验证成功"))
        return self._redirect("/", sid)

    def _create_token(self, form: dict[str, str], session: Session, sid: str | None) -> WebResponse:
        try:
            _info, plaintext = self._store.issue_token(form.get("label", ""))
        except InkpostError as exc:
            session.flashes.append(("error", _zh(exc.message)))
            return self._redirect("/tokens", sid)
        session.reveal = plaintext
        return self._redirect("/tokens", sid)

    def _revoke(self, token_id: str, session: Session, sid: str | None) -> WebResponse:
        if not self._store.revoke_token(token_id):
            return self._text(404, "找不到这个令牌。\n")
        session.flashes.append(("ok", "令牌已吊销"))
        return self._redirect("/tokens", sid)

    def _checked_probe(self, account: Account, password: str) -> None:
        try:
            self._probe(account, password)
        except AuthFailed as exc:
            raw = scrub(exc.message, [password])
            text = (
                "邮箱服务器拒绝登录。请依次检查："
                "① 邮箱地址有没有写错；"
                "② 网页版邮箱里是否已经开启 IMAP/SMTP 服务；"
                "③ 填的是授权码，不是网页登录密码；"
                "④ 授权码是否已经作废（重新生成过就要填新的）。"
            )
            domain = account.address.casefold().rsplit("@", 1)[-1]
            if account.provider == "qq" or domain in {"qq.com", "foxmail.com", "vip.qq.com"}:
                text += "QQ 邮箱短时间内登录太多次也会被拒，可以等几分钟再试。"
            raise ProbeExplanation(text, _technical_detail(raw), auth_failed=True) from None
        except MailError as exc:
            raw = scrub(exc.message, [password])
            if "SMTP" in raw and "IMAP" not in raw:
                where = f"发信服务器 {account.smtp_host}:{account.smtp_port}"
            else:
                where = f"收信服务器 {account.imap_host}:{account.imap_port}"
            text = (
                f"连不上{where}。请检查这台机器能不能上网；"
                "如果是「其他邮箱」，请在高级设置里核对服务器地址和端口。"
            )
            raise ProbeExplanation(text, _technical_detail(raw), auth_failed=False) from None
        except InkpostError as exc:
            raise type(exc)(_zh(scrub(exc.message, [password]))) from None

    def _needs_probe(self, old: AccountRecord, new: AccountRecord, supplied: bool) -> bool:
        if supplied:
            return True
        return (
            old.address != new.address
            or old.imap_host != new.imap_host
            or old.imap_port != new.imap_port
            or old.smtp_host != new.smtp_host
            or old.smtp_port != new.smtp_port
            or old.provider != new.provider
        )

    def _taken_ids(self) -> set[str]:
        taken = {item.id for item in self._store.records()}
        taken.update(self._reserved())
        return taken

    def _address_owner(self, address: str, ignore_id: str | None = None) -> str | None:
        folded = address.strip().casefold()
        if "@" not in folded:
            return None
        for item in self._store.records():
            if item.id != ignore_id and item.address.casefold() == folded:
                return item.id
        for item in self._reserved_accounts():
            if item.id != ignore_id and item.address.casefold() == folded:
                return item.id
        return None

    def _ensure_available(self, account_id: str, *, creating: bool) -> None:
        for existing in self._taken_ids():
            if existing != account_id and existing.casefold() == account_id.casefold():
                raise ValidationError(f"编号 {account_id} 和已有的 {existing} 只差大小写，请换一个")
        if account_id in self._reserved():
            raise ValidationError(f"编号 {account_id} 已在配置文件里")
        if creating and self._store.record(account_id) is not None:
            raise ValidationError(f"编号 {account_id} 已经存在")

    def _existing(self, account_id: str) -> AccountRecord | None:
        try:
            reject_header_injection(account_id, "account id")
        except ValidationError:
            return None
        return self._store.record(account_id)

    def _blank_form(
        self,
        session: Session,
        error: str | None,
        form: dict[str, str] | None = None,
        detail: str | None = None,
    ) -> str:
        form = form or {}
        provider = form.get("provider") or "126"
        if provider not in {"126", "163", "qq", "custom"}:
            provider = "126"
        imap_host, imap_port, smtp_host, smtp_port = _server_fields(provider, form, None)
        return render_account_form(
            csrf=session.csrf,
            editing=False,
            error=error,
            detail=detail,
            send_email=self._send_email,
            oauth_enabled=self._oauth_is_enabled(),
            provider=provider,
            account_id="",
            address=form.get("address", ""),
            mode=form.get("mode") or "readonly",
            imap_host=imap_host,
            imap_port=imap_port,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
        )

    def _edit_form(
        self,
        session: Session,
        record: AccountRecord,
        error: str | None,
        form: dict[str, str] | None = None,
        detail: str | None = None,
    ) -> str:
        form = form or {}
        provider = form.get("provider") or record.provider
        if provider not in {"126", "163", "qq", "custom"}:
            provider = record.provider
        imap_host, imap_port, smtp_host, smtp_port = _server_fields(provider, form, record)
        return render_account_form(
            csrf=session.csrf,
            editing=True,
            error=error,
            detail=detail,
            send_email=self._send_email,
            oauth_enabled=self._oauth_is_enabled(),
            provider=provider,
            account_id=record.id,
            address=form.get("address", record.address),
            mode=form.get("mode") or record.mode,
            imap_host=imap_host,
            imap_port=imap_port,
            smtp_host=smtp_host,
            smtp_port=smtp_port,
        )

    def _session_from(self, headers: Mapping[str, str]) -> tuple[str | None, Session | None]:
        raw = headers.get("cookie", "")
        sid = ""
        for piece in raw.split(";"):
            name, _, value = piece.strip().partition("=")
            if name == "inkpost_session":
                sid = value
                break
        with self._lock:
            session = self._sessions.get(sid)
            if session is None:
                return None, None
            if time.monotonic() - session.created > SESSION_TTL:
                self._sessions.pop(sid, None)
                return None, None
            return sid, session

    def _ensure(
        self, sid: str | None, session: Session | None, *, admin: bool = False
    ) -> tuple[str, Session, bool]:
        with self._lock:
            if sid and session is not None and self._sessions.get(sid) is session:
                return sid, session, False
            new_id = secrets.token_urlsafe(32)
            created = Session(
                csrf=secrets.token_urlsafe(32),
                admin=admin,
                created=time.monotonic(),
            )
            self._sessions[new_id] = created
            if len(self._sessions) > 1000:
                oldest = min(self._sessions, key=lambda key: self._sessions[key].created)
                self._sessions.pop(oldest, None)
            return new_id, created, True

    def _drop_session(self, sid: str | None) -> None:
        with self._lock:
            self._sessions.pop(sid or "", None)

    def _reserve_attempt(self, ip: str) -> bool:
        """Count this attempt before the password check. False means the IP is over the limit."""
        return self._throttle.reserve(f"console:{ip}")

    def _clear_failures(self, ip: str) -> None:
        self._throttle.clear(f"console:{ip}")

    def _setup_code_ok(self, given: str) -> bool:
        expected = self._setup_code or ""
        if not isinstance(given, str) or len(given) != len(expected) or expected == "":
            return False
        return secrets.compare_digest(given, expected)

    def _csrf(self, session: Session | None, form: dict[str, str]) -> bool:
        if session is None:
            return False
        given = form.get("csrf", "")
        if len(given) != len(session.csrf):
            return False
        return secrets.compare_digest(given, session.csrf)

    def _html(self, status: int, page: str, session_id: str | None) -> WebResponse:
        body = page.encode("utf-8")
        headers = [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            (
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; "
                "script-src 'unsafe-inline'; form-action 'self'; base-uri 'none'",
            ),
        ]
        if session_id:
            headers.append(("Set-Cookie", _cookie(session_id)))
        return WebResponse(status, body, headers)

    def _text(self, status: int, message: str) -> WebResponse:
        body = message.encode("utf-8")
        return WebResponse(
            status,
            body,
            [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
            ],
        )

    def _redirect(
        self, location: str, session_id: str | None = None, *, clear_cookie: bool = False
    ) -> WebResponse:
        headers = [
            ("Location", location),
            ("Content-Length", "0"),
            ("Cache-Control", "no-store"),
        ]
        if clear_cookie:
            headers.append(("Set-Cookie", _cookie("", clear=True)))
        elif session_id:
            headers.append(("Set-Cookie", _cookie(session_id)))
        return WebResponse(303, b"", headers)


def _clock(stamp: int | None) -> str:
    if not stamp:
        return "还没有"
    return datetime.datetime.fromtimestamp(stamp, tz=datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cookie(sid: str, *, clear: bool = False) -> str:
    if clear:
        return "inkpost_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
    return f"inkpost_session={sid}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL}"


def _form(body: bytes) -> dict[str, str]:
    try:
        text = body.decode("utf-8")
    except UnicodeError:
        raise ValidationError("form body must be UTF-8") from None
    parsed = urllib.parse.parse_qs(text, keep_blank_values=True)
    return {key: values[-1] for key, values in parsed.items()}


def _password_problem(password: str, confirm: str) -> str | None:
    if len(password) < 8 or len(password) > 256:
        return "口令至少 8 位，最多 256 位"
    if password != confirm:
        return "两次输入的口令不一致"
    if any(ch in password for ch in "\r\n\x00"):
        return "口令里不能包含换行"
    return None


def _zh(message: str) -> str:
    """Turn internal validation text into a sentence for the console."""
    table = {
        "address is required": "请填写邮箱地址",
        "address is not a bare email address": "邮箱地址格式不对，例如 yourname@126.com",
        "authorization code is empty": "请填写授权码",
        "authorization code is too long": "授权码太长",
        "custom provider needs imap_host and smtp_host": (
            "其他邮箱需要在高级设置里填写收信服务器和发信服务器"
        ),
        "too many accounts": "账号数量已达上限",
        "too many tokens; revoke one first": "令牌太多了，请先吊销一个",
        "token label is invalid": "令牌名称太长或包含换行",
        "provider is invalid": "请选择邮箱类型",
        "form body must be UTF-8": "提交内容有乱码，请刷新页面重试",
    }
    if message in table:
        return table[message]
    if message.endswith("must be a TCP port"):
        return "端口必须是 1 到 65535 的数字"
    if message.endswith("is invalid") and "host" in message:
        return "服务器地址格式不对，例如 imap.example.com"
    if message.startswith("provider must be") or message.startswith("provider is"):
        return "请选择邮箱类型"
    if "header injection" in message:
        return "内容里不能包含换行"
    if "UTF-8" in message:
        return "提交内容有乱码，请刷新页面重试"
    return message


def _technical_detail(raw: str) -> str | None:
    text = raw.strip()
    if not text or text == "***":
        return None
    return text


def _server_fields(
    provider: str, form: dict[str, str], record: AccountRecord | None
) -> tuple[str, str, str, str]:
    """Preset mailboxes do not show server inputs; only custom keeps what the user typed."""
    if provider != "custom":
        return "", "993", "", "465"
    if record is None:
        return (
            form.get("imap_host", ""),
            form.get("imap_port", "993"),
            form.get("smtp_host", ""),
            form.get("smtp_port", "465"),
        )
    return (
        form.get("imap_host", record.imap_host),
        form.get("imap_port", str(record.imap_port)),
        form.get("smtp_host", record.smtp_host),
        form.get("smtp_port", str(record.smtp_port)),
    )


def _record_from_form(
    form: dict[str, str],
    *,
    status: str,
    account_id: str | None = None,
) -> AccountRecord:
    provider = form.get("provider", "")
    if provider == "outlook":
        raise ValidationError("微软登录还不能用")
    imap_port = _optional_int(form.get("imap_port", ""))
    smtp_port = _optional_int(form.get("smtp_port", ""))
    return build_account_record(
        account_id=account_id or form.get("account_id", ""),
        provider=provider,
        address=form.get("address", ""),
        mode=form.get("mode") or "readonly",
        imap_host=form.get("imap_host") or None,
        imap_port=imap_port,
        smtp_host=form.get("smtp_host") or None,
        smtp_port=smtp_port,
        status=status,
    )


def _optional_int(value: str) -> int | None:
    text = value.strip()
    if text == "":
        return None
    if not text.isdigit():
        raise ValidationError("端口必须是 1 到 65535 的数字")
    return int(text)


def _replace_status(record: AccountRecord, status: str) -> AccountRecord:
    return AccountRecord(
        id=record.id,
        provider=record.provider,
        address=record.address,
        mode=record.mode,
        imap_host=record.imap_host,
        imap_port=record.imap_port,
        smtp_host=record.smtp_host,
        smtp_port=record.smtp_port,
        requires_id=record.requires_id,
        local_keyword_search=record.local_keyword_search,
        status=status,
        trash=record.trash,
        drafts=record.drafts,
        sent=record.sent,
        junk=record.junk,
    )
