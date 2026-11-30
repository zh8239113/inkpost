"""imaplib adapter. DEBUG logging is never enabled: it would record LOGIN."""

from __future__ import annotations

import imaplib
import ssl
from typing import Any

from inkpost.errors import AuthFailed, MailError, ValidationError
from inkpost.imap_proto import (
    FetchedMessage,
    MailboxInfo,
    parse_fetch,
    parse_list_response,
    parse_search_uids,
)
from inkpost.safety import exception_text, quote_imap, validate_fetch_items, validate_uid_set

_STORE_ACTIONS = {"+FLAGS", "-FLAGS", "+FLAGS.SILENT", "-FLAGS.SILENT"}
_STORE_FLAGS = {"\\Seen", "\\Flagged", "\\Deleted", "\\Draft"}


def _register_id_command() -> None:
    """NetEase requires ID, which the stdlib command table does not know."""
    imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))


_register_id_command()


class ImaplibConnection:
    """UID-only IMAP session over implicit TLS.

    There is no ``expunge()`` and no ``close()``: CLOSE expunges every ``\\Deleted``
    message in the mailbox. Removal goes through ``UID EXPUNGE`` and only when
    UIDPLUS is advertised.
    """

    def __init__(self, imap: Any) -> None:
        self._imap = imap
        self._capabilities: set[str] = set()

    @classmethod
    def connect(cls, host: str, port: int, timeout: float = 30) -> ImaplibConnection:
        _register_id_command()
        try:
            imap = imaplib.IMAP4_SSL(
                host,
                port,
                ssl_context=_verified_tls_context(),
                timeout=timeout,
            )
        except OSError as exc:
            raise MailError("IMAP connection failed") from exc
        return cls(imap)

    def login(self, username: str, password: str) -> None:
        try:
            typ, data = self._imap.login(username, password)
        except imaplib.IMAP4.error as exc:
            raise AuthFailed(exception_text(exc)) from None
        try:
            self._check(typ, data)
        except MailError as exc:
            raise AuthFailed(exc.message) from None
        try:
            typ, data = self._imap.capability()
        except imaplib.IMAP4.error as exc:
            raise MailError(exception_text(exc)) from None
        self._check(typ, data)
        blob = b" ".join(part for part in (data or []) if isinstance(part, bytes))
        self._capabilities = {token.upper() for token in blob.decode("ascii", "replace").split()}

    def id(self, fields: tuple[tuple[str, str], ...]) -> None:
        _register_id_command()
        parts: list[str] = []
        for key, value in fields:
            parts.append(quote_imap(key))
            parts.append(quote_imap(value))
        argument = "(" + " ".join(parts) + ")"
        try:
            typ, data = self._imap._simple_command("ID", argument)
            typ, data = self._imap._untagged_response(typ, data, "ID")
        except imaplib.IMAP4.error as exc:
            raise MailError(exception_text(exc)) from None
        self._check(typ, data)

    def capabilities(self) -> set[str]:
        return set(self._capabilities)

    def list_mailboxes(self) -> list[MailboxInfo]:
        typ, data = self._call(self._imap.list)
        self._check(typ, data)
        boxes: list[MailboxInfo] = []
        for line in data or []:
            if not line:
                continue
            boxes.append(parse_list_response(line))
        return boxes

    def select(self, mailbox_mutf7: str, readonly: bool) -> int | None:
        typ, data = self._call(self._imap.select, quote_imap(mailbox_mutf7), readonly)
        self._check(typ, data)
        try:
            _typ, validity = self._imap.response("UIDVALIDITY")
        except (imaplib.IMAP4.error, AttributeError):
            return None
        return _parse_uidvalidity(validity)

    def uid_search(self, criteria: str) -> list[int]:
        if not criteria or any(ch in criteria for ch in "\r\n\x00"):
            raise ValidationError("invalid search criteria")
        argument: str | bytes
        if criteria.isascii():
            argument = criteria
        else:
            argument = ("CHARSET UTF-8 " + criteria).encode("utf-8")
        typ, data = self._call(self._imap.uid, "SEARCH", argument)
        self._check(typ, data)
        return parse_search_uids(list(data or []))

    def uid_fetch(self, uid_set: str, items: str) -> list[FetchedMessage]:
        validate_uid_set(uid_set)
        validate_fetch_items(items)
        typ, data = self._call(self._imap.uid, "FETCH", uid_set, items)
        self._check(typ, data)
        return parse_fetch(list(data or []))

    def uid_store(self, uid_set: str, action: str, flag: str) -> None:
        validate_uid_set(uid_set)
        if action not in _STORE_ACTIONS:
            raise ValidationError("invalid STORE action")
        if flag not in _STORE_FLAGS:
            raise ValidationError("invalid flag")
        typ, data = self._call(self._imap.uid, "STORE", uid_set, action, f"({flag})")
        self._check(typ, data)

    def uid_copy(self, uid_set: str, mailbox_mutf7: str) -> None:
        validate_uid_set(uid_set)
        typ, data = self._call(self._imap.uid, "COPY", uid_set, quote_imap(mailbox_mutf7))
        self._check(typ, data)

    def uid_move(self, uid_set: str, mailbox_mutf7: str) -> None:
        if "MOVE" not in self._capabilities:
            raise MailError("MOVE is not supported")
        validate_uid_set(uid_set)
        typ, data = self._call(self._imap.uid, "MOVE", uid_set, quote_imap(mailbox_mutf7))
        self._check(typ, data)

    def uid_expunge(self, uid_set: str) -> None:
        if "UIDPLUS" not in self._capabilities:
            raise MailError(
                "UIDPLUS is not supported; refusing to EXPUNGE because it would affect "
                "the whole mailbox"
            )
        validate_uid_set(uid_set)
        typ, data = self._call(self._imap.uid, "EXPUNGE", uid_set)
        self._check(typ, data)

    def append(self, mailbox_mutf7: str, flag: str, message: bytes) -> None:
        if flag != "\\Draft":
            raise ValidationError("APPEND only sets the Draft flag")
        if not isinstance(message, bytes):
            raise ValidationError("message must be bytes")
        typ, data = self._call(self._imap.append, quote_imap(mailbox_mutf7), flag, None, message)
        self._check(typ, data)

    def logout(self) -> None:
        try:
            self._imap.logout()
        except Exception:
            return

    def _call(self, method: Any, *args: Any) -> tuple[str, list[Any]]:
        try:
            return method(*args)
        except imaplib.IMAP4.error as exc:
            raise MailError(exception_text(exc)) from None

    @staticmethod
    def _check(typ: str, data: object) -> None:
        if typ == "OK":
            return
        text = ""
        if isinstance(data, list) and data:
            last = data[-1]
            if isinstance(last, bytes):
                text = last.decode("utf-8", "replace")
            elif last is not None:
                text = str(last)
        raise MailError(text or "IMAP command failed")


def connect_imap(account: Any) -> ImaplibConnection:
    return ImaplibConnection.connect(account.imap_host, account.imap_port)


def _verified_tls_context() -> ssl.SSLContext:
    """Default trust store, required certs, and hostname checks. No opt-out."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _parse_uidvalidity(data: object) -> int | None:
    if not isinstance(data, list) or not data or data[0] in (None, b"", b" "):
        return None
    raw = data[0]
    if isinstance(raw, bytes):
        text = raw.decode("ascii", "replace").strip()
    else:
        text = str(raw).strip()
    if text.isdigit() and int(text) > 0:
        return int(text)
    return None
