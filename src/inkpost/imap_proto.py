"""IMAP list/fetch parsing and the connection surface used by the mail service."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from inkpost.errors import MailError
from inkpost.utf7 import decode_mutf7

HEADER_ITEMS = "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])"
SUMMARY_ITEMS = (
    "(UID FLAGS RFC822.SIZE BODYSTRUCTURE "
    "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE CONTENT-TYPE)])"
)
FULL_ITEMS = "(UID FLAGS BODY.PEEK[])"


@dataclass(frozen=True)
class MailboxInfo:
    name: str
    flags: frozenset[str]
    delimiter: str | None = "/"


@dataclass(frozen=True)
class FetchedMessage:
    uid: int
    flags: frozenset[str]
    raw: bytes
    bodystructure: str = ""


class ImapConnection(Protocol):
    def login(self, username: str, password: str) -> None: ...

    def id(self, fields: tuple[tuple[str, str], ...]) -> None: ...

    def capabilities(self) -> set[str]: ...

    def list_mailboxes(self) -> list[MailboxInfo]: ...

    def select(self, mailbox_mutf7: str, readonly: bool) -> int | None: ...

    def uid_search(self, criteria: str) -> list[int]: ...

    def uid_fetch(self, uid_set: str, items: str) -> list[FetchedMessage]: ...

    def uid_store(self, uid_set: str, action: str, flag: str) -> None: ...

    def uid_copy(self, uid_set: str, mailbox_mutf7: str) -> None: ...

    def uid_move(self, uid_set: str, mailbox_mutf7: str) -> None: ...

    def uid_expunge(self, uid_set: str) -> None: ...

    def append(self, mailbox_mutf7: str, flag: str, message: bytes) -> None: ...

    def logout(self) -> None: ...


def parse_list_response(line: bytes | str | tuple) -> MailboxInfo:
    text = _list_text(line).strip()
    matched = re.match(r"\*\s+LIST\s+(.*)\Z", text, flags=re.IGNORECASE)
    if matched:
        text = matched.group(1).strip()
    if not text.startswith("("):
        raise MailError("invalid LIST response")
    end = text.find(")")
    if end < 0:
        raise MailError("invalid LIST response")
    flag_body = text[1:end].strip()
    flags = frozenset(flag_body.split()) if flag_body else frozenset()
    index = end + 1
    index = _skip_spaces(text, index)
    if text.startswith("NIL", index):
        delimiter: str | None = None
        index += 3
    elif index < len(text) and text[index] == '"':
        delimiter, index = _read_quoted(text, index)
    else:
        raise MailError("invalid LIST delimiter")
    index = _skip_spaces(text, index)
    if index >= len(text):
        raise MailError("LIST response missing mailbox name")
    if text[index] == '"':
        name, _index = _read_quoted(text, index)
    else:
        name = text[index:].strip()
    try:
        decoded = decode_mutf7(name)
    except ValueError:
        raise MailError("cannot decode mailbox name") from None
    return MailboxInfo(name=decoded, flags=flags, delimiter=delimiter)


def parse_fetch(data: list[object]) -> list[FetchedMessage]:
    """Parse imaplib FETCH data.

    Literal trailers are part of the same FETCH even when UID or FLAGS come after
    the message bytes. A new response starts at the next ``n (`` line or tuple.
    """
    messages: list[FetchedMessage] = []
    pending_meta: bytes | None = None
    pending_literal: bytes | None = None

    def finish() -> None:
        nonlocal pending_meta, pending_literal
        if pending_meta is None:
            return
        messages.append(_message_from_meta(pending_meta, pending_literal))
        pending_meta = None
        pending_literal = None

    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            finish()
            if len(item) < 2 or not isinstance(item[0], bytes) or not isinstance(item[1], bytes):
                raise MailError("unexpected FETCH response")
            pending_meta = item[0]
            pending_literal = item[1]
            continue
        if isinstance(item, bytes):
            if pending_meta is not None and not _starts_fetch(item):
                pending_meta = pending_meta + b" " + item
                continue
            if _starts_fetch(item):
                finish()
                pending_meta = item
                pending_literal = None
    finish()
    return messages


def parse_search_uids(data: list[object] | None) -> list[int]:
    if not data or data[0] in (None, b"", b" "):
        return []
    raw = data[0]
    if isinstance(raw, bytes):
        text = raw.decode("ascii", "replace")
    elif isinstance(raw, str):
        text = raw
    else:
        raise MailError("unexpected UID SEARCH response")
    uids: list[int] = []
    for piece in text.split():
        if not piece.isdigit() or int(piece) <= 0:
            raise MailError("unexpected token in UID SEARCH response")
        uids.append(int(piece))
    return uids


def _list_text(line: bytes | str | tuple) -> str:
    if isinstance(line, bytes):
        return line.decode("ascii", "replace")
    if isinstance(line, str):
        return line
    if isinstance(line, tuple):
        parts: list[bytes] = []
        for part in line:
            if isinstance(part, bytes):
                parts.append(part)
            else:
                raise MailError("unexpected LIST response")
        return b"".join(parts).decode("ascii", "replace")
    raise MailError("unexpected LIST response")


def _skip_spaces(text: str, index: int) -> int:
    while index < len(text) and text[index] == " ":
        index += 1
    return index


def _read_quoted(text: str, index: int) -> tuple[str, int]:
    if text[index] != '"':
        raise MailError("expected quoted IMAP string")
    index += 1
    chars: list[str] = []
    while index < len(text):
        char = text[index]
        if char == "\\":
            if index + 1 >= len(text):
                raise MailError("bad quoted IMAP string")
            chars.append(text[index + 1])
            index += 2
            continue
        if char == '"':
            return "".join(chars), index + 1
        chars.append(char)
        index += 1
    raise MailError("unterminated quoted IMAP string")


def _starts_fetch(item: bytes) -> bool:
    return re.match(rb"\d+ \(", item) is not None


def _message_from_meta(meta: bytes, literal: bytes | None) -> FetchedMessage:
    text = meta.decode("ascii", "replace")
    uid_match = re.search(r"\bUID (\d+)", text)
    if not uid_match:
        raise MailError("FETCH response did not include UID")
    flags_match = re.search(r"FLAGS \(([^)]*)\)", text)
    flags: frozenset[str] = frozenset()
    if flags_match and flags_match.group(1).strip():
        flags = frozenset(flags_match.group(1).split())
    return FetchedMessage(
        uid=int(uid_match.group(1)),
        flags=flags,
        raw=literal or b"",
        bodystructure=_extract_bodystructure(text),
    )


def _extract_bodystructure(text: str) -> str:
    match = re.search(r"BODYSTRUCTURE ", text, flags=re.IGNORECASE)
    if not match:
        return ""
    rest = text[match.end() :]
    if rest.startswith("NIL"):
        return "NIL"
    if rest.startswith("("):
        return _balanced(rest)
    return rest.split(" ", 1)[0]


def _balanced(text: str) -> str:
    depth = 0
    in_quote = False
    escape = False
    for index, char in enumerate(text):
        if in_quote:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_quote = False
            continue
        if char == '"':
            in_quote = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[: index + 1]
    return text
