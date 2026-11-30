"""LAN account console. Sessions stay in memory; secrets stay in the vault."""

from __future__ import annotations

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
from inkpost.console_pages import render_account_form, render_home, render_login, render_setup
from inkpost.errors import AuthFailed, InkpostError, ValidationError
from inkpost.probe import probe_account
from inkpost.safety import reject_header_injection, scrub
from inkpost.vault import AccountRecord, DataStore, build_account_record

_log = logging.getLogger("inkpost.console")

SESSION_TTL = 12 * 60 * 60
LOGIN_LIMIT = 5
LOGIN_WINDOW = 10 * 60
_SCRYPT_CONCURRENCY = 2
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
        allow_public: bool = False,
    ) -> None:
        self._store = store
        self._probe = probe or probe_account
        self._reserved = reserved_ids or (lambda: set())
        self.allow_public = allow_public
        self._sessions: dict[str, Session] = {}
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._scrypt = threading.BoundedSemaphore(_SCRYPT_CONCURRENCY)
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
            return self._text(
                403,
                "Inkpost console refuses connections from non-private addresses.\n",
            )
        verb = method.upper()
        if verb not in {"GET", "POST"}:
            return self._text(405, "method not allowed\n")
        if len(body) > _MAX_BODY:
            return self._text(413, "request body is too large\n")
        path = urllib.parse.urlsplit(target).path or "/"
        parts = [urllib.parse.unquote(piece) for piece in path.split("/") if piece]
        if any(piece in {".", ".."} for piece in parts):
            return self._text(404, "not found\n")
        sid, session = self._session_from(headers)
        try:
            if verb == "GET":
                return self._get(path, parts, sid, session)
            form = _form(body)
            return self._post(path, parts, form, sid, session, client_ip)
        except InkpostError as exc:
            return self._text(400, scrub(exc.message, []) + "\n")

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
            return self._home(session, sid)
        if path == "/accounts/new":
            return self._html(200, self._blank_form(session, error=None), None)
        if len(parts) == 3 and parts[0] == "accounts" and parts[2] == "edit":
            record = self._existing(parts[1])
            if record is None:
                return self._text(404, "not found\n")
            return self._html(200, self._edit_form(session, record, error=None), None)
        return self._text(404, "not found\n")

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
            return self._text(403, "cross-site request blocked\n")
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
            return self._text(429, "too many attempts; try again later\n")
        if not self._setup_code_ok(form.get("setup_code", "")):
            _log.info("admin setup rejected from %s", client_ip)
            return self._html(
                400,
                render_setup(csrf=session.csrf, error="设置码不正确 / Setup code is wrong"),
                None,
            )
        password = form.get("password", "")
        confirm = form.get("confirm", "")
        error = _password_problem(password, confirm)
        if error:
            _log.info("admin setup rejected from %s", client_ip)
            return self._html(400, render_setup(csrf=session.csrf, error=error), None)
        with self._scrypt:
            self._store.set_admin_password(password)
        self._clear_failures(client_ip)
        self._setup_code = None
        self._drop_session(sid)
        new_id, new_session, _fresh = self._ensure(None, None, admin=True)
        new_session.flashes.append(("ok", "口令已保存 / Password saved"))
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
            return self._text(403, "cross-site request blocked\n")
        assert session is not None
        if not self._reserve_attempt(client_ip):
            return self._text(429, "too many login attempts; try again later\n")
        password = form.get("password", "")
        with self._scrypt:
            ok = self._store.admin_password_ok(password)
        if not ok:
            _log.info("admin login failed from %s", client_ip)
            return self._html(
                401,
                render_login(csrf=session.csrf, error="口令不正确 / Wrong password"),
                None,
            )
        self._clear_failures(client_ip)
        self._drop_session(sid)
        new_id, _new_session, _fresh = self._ensure(None, None, admin=True)
        return self._redirect("/", new_id)

    def _home(self, session: Session, sid: str | None) -> WebResponse:
        flashes = list(session.flashes)
        reveal = session.reveal
        session.flashes.clear()
        session.reveal = None
        page = render_home(
            csrf=session.csrf,
            accounts=self._store.records(),
            tokens=self._store.tokens(),
            flashes=flashes,
            reveal=reveal,
        )
        return self._html(200, page, None)

    def _create(self, form: dict[str, str], session: Session, sid: str | None) -> WebResponse:
        code = form.get("authorization_code", "")
        try:
            record = _record_from_form(form, status="ok")
            self._ensure_available(record.id, creating=True)
            self._checked_probe(record.to_account(), code)
        except InkpostError as exc:
            if isinstance(exc, AuthFailed):
                _log.info("authorization failed while saving a new account")
            page = self._blank_form(session, error=_safe(exc, code), form=form)
            return self._html(400, page, None)
        self._store.save_account(record, code)
        session.flashes.append(("ok", f"已保存 {record.id} / Saved {record.id}"))
        return self._redirect("/", sid)

    def _update(
        self, account_id: str, form: dict[str, str], session: Session, sid: str | None
    ) -> WebResponse:
        current = self._existing(account_id)
        if current is None:
            return self._text(404, "not found\n")
        code = form.get("authorization_code", "")
        supplied = code.strip() != ""
        try:
            record = _record_from_form(form, status=current.status, account_id=current.id)
            if record.id != current.id:
                raise ValidationError("account id cannot be changed")
            secret = code if supplied else None
            if self._needs_probe(current, record, supplied):
                probe_secret = code if supplied else self._store.get_secret(current.id)
                self._checked_probe(record.to_account(), probe_secret)
                record = _replace_status(record, "ok")
                secret = probe_secret if supplied else None
        except AuthFailed as exc:
            if not supplied:
                self._store.set_status(current.id, "auth_failed")
                _log.info("authorization failed for account %s", current.id)
            else:
                _log.info("replacement authorization code was rejected for account %s", current.id)
            hidden = code if supplied else ""
            page = self._edit_form(session, current, error=_safe(exc, hidden), form=form)
            return self._html(400, page, None)
        except InkpostError as exc:
            hidden = code if supplied else ""
            page = self._edit_form(session, current, error=_safe(exc, hidden), form=form)
            return self._html(400, page, None)
        self._store.save_account(record, secret if supplied else None)
        session.flashes.append(("ok", f"已更新 {record.id} / Updated {record.id}"))
        return self._redirect("/", sid)

    def _delete(self, account_id: str, session: Session, sid: str | None) -> WebResponse:
        if self._existing(account_id) is None:
            return self._text(404, "not found\n")
        self._store.delete_account(account_id)
        session.flashes.append(("ok", f"已删除 {account_id} / Deleted {account_id}"))
        return self._redirect("/", sid)

    def _retest(self, account_id: str, session: Session, sid: str | None) -> WebResponse:
        record = self._existing(account_id)
        if record is None:
            return self._text(404, "not found\n")
        try:
            secret = self._store.get_secret(record.id)
            self._checked_probe(record.to_account(), secret)
        except AuthFailed as exc:
            self._store.set_status(record.id, "auth_failed")
            _log.info("authorization failed for account %s", record.id)
            session.flashes.append(("error", _safe(exc, secret)))
            return self._redirect("/", sid)
        except InkpostError as exc:
            session.flashes.append(("error", _safe(exc, "")))
            return self._redirect("/", sid)
        self._store.set_status(record.id, "ok")
        session.flashes.append(("ok", f"{record.id} 登录成功 / sign-in ok"))
        return self._redirect("/", sid)

    def _create_token(self, form: dict[str, str], session: Session, sid: str | None) -> WebResponse:
        try:
            _info, plaintext = self._store.issue_token(form.get("label", ""))
        except InkpostError as exc:
            session.flashes.append(("error", exc.message))
            return self._redirect("/", sid)
        session.reveal = plaintext
        return self._redirect("/", sid)

    def _revoke(self, token_id: str, session: Session, sid: str | None) -> WebResponse:
        if not self._store.revoke_token(token_id):
            return self._text(404, "not found\n")
        session.flashes.append(("ok", "token 已吊销 / Token revoked"))
        return self._redirect("/", sid)

    def _checked_probe(self, account: Account, password: str) -> None:
        try:
            self._probe(account, password)
        except AuthFailed as exc:
            raise AuthFailed(scrub(exc.message, [password])) from None
        except InkpostError as exc:
            raise type(exc)(scrub(exc.message, [password])) from None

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

    def _ensure_available(self, account_id: str, *, creating: bool) -> None:
        if account_id in self._reserved():
            raise ValidationError(f"account {account_id} is already in config.toml")
        if creating and self._store.record(account_id) is not None:
            raise ValidationError(f"account {account_id} already exists")

    def _existing(self, account_id: str) -> AccountRecord | None:
        try:
            reject_header_injection(account_id, "account id")
        except ValidationError:
            return None
        return self._store.record(account_id)

    def _blank_form(
        self, session: Session, error: str | None, form: dict[str, str] | None = None
    ) -> str:
        form = form or {}
        provider = form.get("provider") or "126"
        if provider not in {"126", "163", "qq", "custom"}:
            provider = "126"
        return render_account_form(
            csrf=session.csrf,
            editing=False,
            error=error,
            provider=provider,
            account_id=form.get("account_id", ""),
            address=form.get("address", ""),
            mode=form.get("mode") or "readonly",
            imap_host=form.get("imap_host", ""),
            imap_port=form.get("imap_port", "993"),
            smtp_host=form.get("smtp_host", ""),
            smtp_port=form.get("smtp_port", "465"),
        )

    def _edit_form(
        self,
        session: Session,
        record: AccountRecord,
        error: str | None,
        form: dict[str, str] | None = None,
    ) -> str:
        form = form or {}
        provider = form.get("provider") or record.provider
        return render_account_form(
            csrf=session.csrf,
            editing=True,
            error=error,
            provider=provider if provider in {"126", "163", "qq", "custom"} else record.provider,
            account_id=record.id,
            address=form.get("address", record.address),
            mode=form.get("mode") or record.mode,
            imap_host=form.get("imap_host", record.imap_host),
            imap_port=form.get("imap_port", str(record.imap_port)),
            smtp_host=form.get("smtp_host", record.smtp_host),
            smtp_port=form.get("smtp_port", str(record.smtp_port)),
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
        now = time.monotonic()
        with self._lock:
            recent = [stamp for stamp in self._failures.get(ip, []) if now - stamp < LOGIN_WINDOW]
            if len(recent) >= LOGIN_LIMIT:
                self._failures[ip] = recent
                return False
            recent.append(now)
            self._failures[ip] = recent
            return True

    def _clear_failures(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)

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
        return "口令至少 8 位、不超过 256 位 / Use 8 to 256 characters"
    if password != confirm:
        return "两次输入不一致 / The two passwords differ"
    if any(ch in password for ch in "\r\n\x00"):
        return "口令含有非法字符 / Password contains a forbidden character"
    return None


def _record_from_form(
    form: dict[str, str],
    *,
    status: str,
    account_id: str | None = None,
) -> AccountRecord:
    provider = form.get("provider", "")
    if provider == "outlook":
        raise ValidationError("Outlook sign-in is not implemented")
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
        raise ValidationError("port must be a TCP port")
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


def _safe(exc: InkpostError, secret: str) -> str:
    return scrub(exc.message, [secret] if secret else [])
