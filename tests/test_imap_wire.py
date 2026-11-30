import imaplib

import pytest

from inkpost.auth import IMAP_CLIENT_ID
from inkpost.errors import MailError, ValidationError
from inkpost.imap_client import ImaplibConnection
from inkpost.imap_proto import parse_fetch, parse_search_uids
from inkpost.utf7 import encode_mutf7


class DummyImap:
    def __init__(self, caps: bytes = b"IMAP4rev1 UIDPLUS MOVE") -> None:
        self.calls: list[tuple] = []
        self.caps = caps

    def login(self, username: str, password: str):
        self.calls.append(("LOGIN", username))
        return "OK", [b"ok"]

    def capability(self):
        return "OK", [self.caps]

    def _simple_command(self, name: str, *args: object):
        self.calls.append((name, *args))
        return "OK", [b""]

    def _untagged_response(self, typ: str, data: list, name: str):
        return typ, data

    def list(self):
        encoded = encode_mutf7("已删除").encode()
        return "OK", [b'(\\HasNoChildren \\Trash) "/" ' + encoded, b'(\\HasNoChildren) "/" INBOX']

    def select(self, mailbox: str, readonly: bool = False):
        self.calls.append(("SELECT", mailbox, readonly))
        return "OK", [b"1"]

    def response(self, name: str):
        self.calls.append(("RESPONSE", name))
        if name == "UIDVALIDITY":
            return "OK", [b"42"]
        return "OK", [None]

    def uid(self, command: str, *args: object):
        self.calls.append(("UID", command, *args))
        if command == "FETCH":
            return "OK", [
                (b"1 (UID 5 FLAGS (\\Seen) BODY[] {5}", b"hello"),
                b")",
            ]
        if command == "SEARCH":
            return "OK", [b"5 9"]
        return "OK", [None]

    def append(self, mailbox: str, flags: str, date_time: object, message: bytes):
        self.calls.append(("APPEND", mailbox, flags, message))
        return "OK", [b"ok"]

    def logout(self):
        self.calls.append(("LOGOUT",))
        return "BYE", [b""]


def _logged_in(caps: bytes = b"IMAP4rev1 UIDPLUS MOVE") -> tuple[ImaplibConnection, DummyImap]:
    dummy = DummyImap(caps)
    conn = ImaplibConnection(dummy)
    conn.login("you@126.com", "not-recorded")
    return conn, dummy


def test_id_command_is_registered_and_quoted() -> None:
    assert "AUTH" in imaplib.Commands["ID"]
    conn, dummy = _logged_in()
    conn.id(IMAP_CLIENT_ID)
    name, argument = dummy.calls[-1]
    assert name == "ID"
    assert isinstance(argument, str)
    for key in ("name", "version", "vendor", "support-email"):
        assert f'"{key}"' in argument
    assert "\r" not in argument
    assert "\n" not in argument


def test_fetch_search_and_expunge_are_uid_commands() -> None:
    conn, dummy = _logged_in()
    conn.select("INBOX", True)
    assert conn.uid_search("UNSEEN") == [5, 9]
    rows = conn.uid_fetch("5", "(UID FLAGS BODY.PEEK[])")
    assert rows[0].uid == 5
    assert rows[0].raw == b"hello"
    assert "\\Seen" in rows[0].flags
    conn.uid_store("5", "+FLAGS", "\\Seen")
    conn.uid_copy("5", "已删除")
    conn.uid_move("5", "Deleted Messages")
    conn.uid_expunge("5")
    conn.append(encode_mutf7("草稿箱"), "\\Draft", b"raw")
    kinds = [call[0] for call in dummy.calls]
    assert "FETCH" not in kinds
    assert "EXPUNGE" not in kinds
    assert "COPY" not in kinds
    uid_calls = [call for call in dummy.calls if call[0] == "UID"]
    assert ("UID", "SEARCH", "UNSEEN") in uid_calls
    assert ("UID", "FETCH", "5", "(UID FLAGS BODY.PEEK[])") in uid_calls
    assert ("UID", "STORE", "5", "+FLAGS", "(\\Seen)") in uid_calls
    assert ("UID", "EXPUNGE", "5") in uid_calls
    assert ("UID", "MOVE", "5", '"Deleted Messages"') in uid_calls
    assert ("SELECT", '"INBOX"', True) in dummy.calls
    assert not hasattr(ImaplibConnection, "expunge")
    assert not hasattr(ImaplibConnection, "close")


def test_non_peek_fetch_is_refused_before_the_command() -> None:
    conn, dummy = _logged_in()
    with pytest.raises(ValidationError):
        conn.uid_fetch("1", "(BODY[HEADER])")
    with pytest.raises(ValidationError):
        conn.uid_fetch("1", "(RFC822)")
    assert not any(call[0] == "UID" and call[1] == "FETCH" for call in dummy.calls)


def test_expunge_refused_without_uidplus() -> None:
    conn, dummy = _logged_in(b"IMAP4rev1")
    with pytest.raises(MailError, match="UIDPLUS"):
        conn.uid_expunge("4")
    assert not any(call[0] == "UID" and call[1] == "EXPUNGE" for call in dummy.calls)


def test_list_decodes_modified_utf7() -> None:
    conn, _dummy = _logged_in()
    boxes = {box.name: box for box in conn.list_mailboxes()}
    assert boxes["已删除"].flags == frozenset({"\\HasNoChildren", "\\Trash"})
    assert "INBOX" in boxes


def test_parse_fetch_multiple_and_search() -> None:
    data = [
        (b"1 (UID 5 FLAGS (\\Seen) BODY[] {5}", b"hello"),
        b")",
        (b"2 (UID 9 FLAGS () BODY[] {3}", b"bye"),
        b")",
    ]
    rows = parse_fetch(data)
    assert [(row.uid, row.raw) for row in rows] == [(5, b"hello"), (9, b"bye")]
    assert rows[1].flags == frozenset()
    assert parse_search_uids([b"5 9"]) == [5, 9]
    assert parse_search_uids([None]) == []


def test_fetch_keeps_uid_and_flags_that_follow_the_literal() -> None:
    uid_after = [(b"1 (BODY[] {5}", b"hello"), b" UID 5 FLAGS (\\Seen))"]
    row = parse_fetch(uid_after)[0]
    assert row.uid == 5
    assert row.raw == b"hello"
    assert row.flags == frozenset({"\\Seen"})
    flags_after = [(b"1 (UID 5 BODY[] {5}", b"hello"), b" FLAGS (\\Flagged))"]
    flagged = parse_fetch(flags_after)[0]
    assert flagged.uid == 5
    assert flagged.flags == frozenset({"\\Flagged"})
    assert flagged.raw == b"hello"
