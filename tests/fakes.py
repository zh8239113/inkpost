"""In-memory IMAP and SMTP stand-ins. They never open a socket."""

from __future__ import annotations

from inkpost.errors import AuthFailed, MailError
from inkpost.imap_proto import FetchedMessage, MailboxInfo
from inkpost.safety import validate_fetch_items, validate_uid_set
from inkpost.utf7 import decode_mutf7


class FakeImap:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self._caps = {"IMAP4REV1", "UIDPLUS", "MOVE", "ID"}
        self.mailboxes = [
            MailboxInfo("INBOX", frozenset({"\\Inbox"})),
            MailboxInfo("已删除", frozenset()),
            MailboxInfo("草稿箱", frozenset()),
            MailboxInfo("已发送", frozenset()),
            MailboxInfo("垃圾邮件", frozenset()),
        ]
        self.messages: dict[tuple[str, int], bytes] = {}
        self.flags: dict[tuple[str, int], set[str]] = {}
        self.login_error: str | None = None
        self.selected: str | None = None
        self.readonly = False
        self.uidvalidity = 1

    def login(self, username: str, password: str) -> None:
        self.calls.append(("LOGIN", username))
        if not password:
            raise MailError("empty password")
        if self.login_error:
            raise AuthFailed(self.login_error)

    def id(self, fields: tuple[tuple[str, str], ...]) -> None:
        self.calls.append(("ID", tuple(fields)))

    def capabilities(self) -> set[str]:
        return set(self._caps)

    def list_mailboxes(self) -> list[MailboxInfo]:
        self.calls.append(("LIST",))
        return list(self.mailboxes)

    def select(self, mailbox_mutf7: str, readonly: bool) -> int:
        self.calls.append(("SELECT", mailbox_mutf7, readonly))
        self.selected = decode_mutf7(mailbox_mutf7)
        self.readonly = readonly
        return self.uidvalidity

    def uid_search(self, criteria: str) -> list[int]:
        self.calls.append(("UID SEARCH", criteria))
        return sorted(uid for (folder, uid) in self.messages if folder == self.selected)

    def uid_fetch(self, uid_set: str, items: str) -> list[FetchedMessage]:
        validate_uid_set(uid_set)
        validate_fetch_items(items)
        self.calls.append(("UID FETCH", uid_set, items))
        rows: list[FetchedMessage] = []
        full_body = "BODY.PEEK[]" in items
        header_only = "BODY.PEEK[HEADER" in items and not full_body
        wants_structure = "BODYSTRUCTURE" in items.upper()
        for piece in uid_set.split(","):
            uid = int(piece)
            key = (self.selected, uid)
            if key not in self.messages:
                continue
            raw = self.messages[key]
            if header_only:
                head, _sep, _rest = raw.partition(b"\r\n\r\n")
                payload = head + b"\r\n\r\n"
            else:
                payload = raw
            structure = _bodystructure(raw) if wants_structure else ""
            rows.append(
                FetchedMessage(
                    uid=uid,
                    flags=frozenset(self.flags.get(key, set())),
                    raw=payload,
                    bodystructure=structure,
                )
            )
        return rows

    def uid_store(self, uid_set: str, action: str, flag: str) -> None:
        validate_uid_set(uid_set)
        self.calls.append(("UID STORE", uid_set, action, flag))
        for piece in uid_set.split(","):
            key = (self.selected, int(piece))
            current = set(self.flags.get(key, set()))
            if action.startswith("+"):
                current.add(flag)
            elif action.startswith("-"):
                current.discard(flag)
            self.flags[key] = current

    def uid_copy(self, uid_set: str, mailbox_mutf7: str) -> None:
        validate_uid_set(uid_set)
        self.calls.append(("UID COPY", uid_set, mailbox_mutf7))

    def uid_move(self, uid_set: str, mailbox_mutf7: str) -> None:
        if "MOVE" not in {item.upper() for item in self._caps}:
            raise MailError("MOVE is not supported")
        validate_uid_set(uid_set)
        self.calls.append(("UID MOVE", uid_set, mailbox_mutf7))

    def uid_expunge(self, uid_set: str) -> None:
        if "UIDPLUS" not in {item.upper() for item in self._caps}:
            raise MailError("UIDPLUS is not supported; refusing to EXPUNGE")
        validate_uid_set(uid_set)
        self.calls.append(("UID EXPUNGE", uid_set))

    def append(self, mailbox_mutf7: str, flag: str, message: bytes) -> None:
        self.calls.append(("APPEND", mailbox_mutf7, flag, message))

    def logout(self) -> None:
        self.calls.append(("LOGOUT",))


class FakeSmtp:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.messages: list[object] = []
        self.login_error: str | None = None

    def login(self, username: str, password: str) -> None:
        self.calls.append(("LOGIN", username))
        if not password:
            raise MailError("empty password")
        if self.login_error:
            raise AuthFailed(self.login_error)

    def send_message(self, message: object, from_addr: str, to_addrs: list[str]) -> None:
        self.calls.append(("SEND", from_addr, tuple(to_addrs)))
        self.messages.append(message)

    def quit(self) -> None:
        self.calls.append(("QUIT",))


def _bodystructure(raw: bytes) -> str:
    head = raw.split(b"\r\n\r\n", 1)[0].lower()
    if b"multipart/mixed" in head or b"filename=" in head:
        return '("TEXT" "PLAIN" NIL NIL NIL "7BIT" 1 1) "MIXED"'
    return '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 1 1)'
