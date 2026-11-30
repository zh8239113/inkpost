import base64
from pathlib import Path

import pytest

from inkpost.auth import IMAP_CLIENT_ID
from inkpost.config import FolderOverrides
from inkpost.errors import MailError, PermissionDenied, ValidationError
from inkpost.imap_proto import FULL_ITEMS, MailboxInfo
from inkpost.service import LOCAL_SCAN_LIMIT, UNTRUSTED_NOTICE, MailService
from inkpost.utf7 import encode_mutf7
from tests.conftest import make_account, make_config
from tests.fakes import FakeImap, FakeSmtp
from tests.mailsamples import sample_message


def _service(
    fake: FakeImap,
    smtp: FakeSmtp,
    *,
    account_kwargs: dict | None = None,
    send_email: bool = False,
    allowed_dir: Path | None = None,
) -> MailService:
    account = make_account(**(account_kwargs or {}))
    config = make_config(account, send_email=send_email, allowed_dir=allowed_dir)
    return MailService(
        config,
        imap_factory=lambda _account: fake,
        smtp_factory=lambda _account: smtp,
    )


def test_netease_sends_id_before_mailbox_commands(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    service = _service(fake_imap, fake_smtp)
    service.list_folders("box")
    names = [call[0] for call in fake_imap.calls]
    assert names[:3] == ["LOGIN", "ID", "LIST"]
    assert names[-1] == "LOGOUT"
    fields = dict(fake_imap.calls[1][1])
    assert fields == dict(IMAP_CLIENT_ID)
    assert secret not in repr(fake_imap.calls)


@pytest.mark.parametrize("provider", ["126", "163"])
def test_netease_providers_require_id(secret: str, provider: str) -> None:
    fake = FakeImap()
    account_kwargs = {
        "provider": provider,
        "requires_id": True,
        "address": f"you@{provider}.com",
    }
    service = _service(fake, FakeSmtp(), account_kwargs=account_kwargs)
    service.list_folders("box")
    assert any(call[0] == "ID" for call in fake.calls)


def test_qq_does_not_require_id(secret: str) -> None:
    fake = FakeImap()
    service = _service(
        fake,
        FakeSmtp(),
        account_kwargs={
            "provider": "qq",
            "requires_id": False,
            "local_keyword_search": False,
            "address": "you@qq.com",
            "imap_host": "imap.qq.com",
            "smtp_host": "smtp.qq.com",
        },
    )
    service.list_folders("box")
    assert not any(call[0] == "ID" for call in fake.calls)


def test_login_error_is_scrubbed(secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp) -> None:
    fake_imap.login_error = f"LOGIN failed for {secret}"
    service = _service(fake_imap, fake_smtp)
    with pytest.raises(MailError) as exc:
        service.list_folders("box")
    assert secret not in exc.value.message
    assert "***" in exc.value.message


def test_read_uses_body_peek_and_does_not_mark_seen(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    fake_imap.messages[("INBOX", 7)] = sample_message(subject="Peek me", body="visible")
    fake_imap.flags[("INBOX", 7)] = {"\\Answered"}
    service = _service(fake_imap, fake_smtp)
    result = service.read_message("box", "INBOX", 7)
    fetch = next(call for call in fake_imap.calls if call[0] == "UID FETCH")
    assert fetch[1] == "7"
    assert fetch[2] == FULL_ITEMS
    assert "BODY.PEEK" in fetch[2]
    assert "RFC822" not in fetch[2]
    residual = fetch[2].replace("BODY.PEEK", "")
    assert "BODY[" not in residual
    assert "\\Seen" not in fake_imap.flags[("INBOX", 7)]
    assert result["flags"] == ["\\Answered"]
    assert result["body_text"] == "visible"
    assert result["untrusted"] is True
    assert result["notice"] == UNTRUSTED_NOTICE
    select = next(call for call in fake_imap.calls if call[0] == "SELECT")
    assert select[2] is True
    assert all(call[0] != "FETCH" for call in fake_imap.calls)


def test_uid_validation_happens_before_connect(secret: str) -> None:
    def explode(_account: object) -> FakeImap:
        raise AssertionError("should not connect")

    service = MailService(make_config(), imap_factory=explode, smtp_factory=explode)
    for uid in (0, -1, True):
        with pytest.raises(ValidationError):
            service.read_message("box", "INBOX", uid)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        service.mark_read("box", "INBOX", [])
    with pytest.raises(ValidationError):
        service.mark_read("box", "INBOX", ["1"])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        service.read_message("box", "bad\nfolder", 1)


def test_local_keyword_search_decodes_headers(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    raw = base64.b64encode("发票通知".encode("gb2312")).decode("ascii")
    encoded = f"=?gb2312?B?{raw}?="
    fake_imap.messages[("INBOX", 2)] = sample_message(
        subject_header=encoded, sender="boss@example.com"
    )
    fake_imap.messages[("INBOX", 9)] = sample_message(subject="other", sender="other@example.com")
    fake_imap.messages[("INBOX", 4)] = sample_message(
        subject="发票附件",
        attachments=[("a.pdf", b"%PDF", "application/pdf")],
    )
    service = _service(fake_imap, fake_smtp)
    result = service.search_messages(
        "box",
        sender="boss@example.com",
        subject="发票",
        since="2026-11-01",
        before="2026-12-01",
        unread_only=True,
        limit=20,
    )
    criteria = next(call[1] for call in fake_imap.calls if call[0] == "UID SEARCH")
    assert "SUBJECT" not in criteria
    assert "FROM" not in criteria
    assert "发票" not in criteria
    assert "UNSEEN" in criteria
    assert "SINCE 01-Nov-2026" in criteria
    assert "BEFORE 01-Dec-2026" in criteria
    assert [item["uid"] for item in result["messages"]] == [2]
    assert "发票" in result["messages"][0]["subject"]
    assert result["messages"][0]["untrusted"] is True
    listed = service.search_messages("box", limit=100)
    by_uid = {item["uid"]: item for item in listed["messages"]}
    assert by_uid[4]["has_attachments"] is True
    assert by_uid[2]["has_attachments"] is False


def test_qq_search_uses_the_server(secret: str) -> None:
    fake = FakeImap()
    fake.messages[("INBOX", 1)] = sample_message()
    service = _service(
        fake,
        FakeSmtp(),
        account_kwargs={"provider": "qq", "requires_id": False, "local_keyword_search": False},
    )
    service.search_messages("box", sender="Alice", subject="Hello")
    criteria = next(call[1] for call in fake.calls if call[0] == "UID SEARCH")
    assert "FROM " in criteria
    assert "SUBJECT " in criteria


def test_pagination_and_limit_cap(secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp) -> None:
    for uid in range(1, 6):
        fake_imap.messages[("INBOX", uid)] = sample_message(subject=f"n{uid}")
    service = _service(fake_imap, fake_smtp)
    page = service.search_messages("box", limit=2)
    assert [item["uid"] for item in page["messages"]] == [5, 4]
    assert page["next_cursor"] == 4
    assert page["total"] == 5
    nxt = service.search_messages("box", limit=2, cursor=4)
    assert [item["uid"] for item in nxt["messages"]] == [3, 2]
    with pytest.raises(ValidationError):
        service.search_messages("box", limit=101)


def test_folder_roles_and_encoded_select(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    fake_imap.messages[("已发送", 3)] = sample_message()
    service = _service(fake_imap, fake_smtp)
    folders = {item["name"]: item["role"] for item in service.list_folders("box")["folders"]}
    assert folders["已删除"] == "trash"
    assert folders["草稿箱"] == "drafts"
    assert folders["已发送"] == "sent"
    assert folders["垃圾邮件"] == "junk"
    assert folders["INBOX"] == "inbox"
    service.read_message("box", "已发送", 3)
    assert ("SELECT", encode_mutf7("已发送"), True) in fake_imap.calls


def test_move_uses_uid_move_when_supported(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    service = _service(fake_imap, fake_smtp, account_kwargs={"mode": "draft"})
    result = service.move_to_trash("box", "INBOX", [12, 15])
    assert result["method"] == "MOVE"
    assert result["trash"] == "已删除"
    assert ("UID MOVE", "12,15", encode_mutf7("已删除")) in fake_imap.calls
    assert not any("EXPUNGE" in call[0] for call in fake_imap.calls)


def test_move_fallback_expunges_only_target_uids(secret: str) -> None:
    fake = FakeImap()
    fake._caps = {"IMAP4REV1", "UIDPLUS"}
    service = _service(fake, FakeSmtp(), account_kwargs={"mode": "draft"})
    result = service.move_to_trash("box", "INBOX", [12, 15])
    assert result["method"] == "COPY+EXPUNGE"
    relevant = [
        call
        for call in fake.calls
        if call[0] in {"UID COPY", "UID STORE", "UID EXPUNGE", "UID MOVE", "EXPUNGE"}
    ]
    assert relevant == [
        ("UID COPY", "12,15", encode_mutf7("已删除")),
        ("UID STORE", "12,15", "+FLAGS", "\\Deleted"),
        ("UID EXPUNGE", "12,15"),
    ]


def test_move_refuses_when_folder_is_already_trash(secret: str) -> None:
    fake = FakeImap()
    service = _service(fake, FakeSmtp(), account_kwargs={"mode": "draft"})
    with pytest.raises(ValidationError, match="trash"):
        service.move_to_trash("box", "已删除", [1])
    assert not any(
        call[0] in {"SELECT", "UID MOVE", "UID COPY", "UID STORE", "UID EXPUNGE"}
        for call in fake.calls
    )


def test_move_refuses_without_uidplus(secret: str) -> None:
    fake = FakeImap()
    fake._caps = {"IMAP4REV1"}
    service = _service(fake, FakeSmtp(), account_kwargs={"mode": "full"})
    with pytest.raises(MailError, match="UIDPLUS"):
        service.move_to_trash("box", "INBOX", [4, 9])
    assert not any("EXPUNGE" in call[0] for call in fake.calls)
    assert not any(call[0] in {"UID COPY", "UID STORE", "UID MOVE"} for call in fake.calls)


def test_flags_and_draft_append(secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp) -> None:
    service = _service(fake_imap, fake_smtp, account_kwargs={"mode": "draft"})
    service.mark_read("box", "INBOX", [8])
    service.mark_unread("box", "INBOX", [8])
    service.flag("box", "INBOX", [8], flagged=True)
    service.flag("box", "INBOX", [8], flagged=False)
    saved = service.save_draft(
        "box",
        to="Bob <bob@example.com>",
        subject="Draft",
        body="hello",
        cc="cc@example.com",
        bcc="bcc@example.com",
        in_reply_to="<mid@example.com>",
    )
    assert saved["folder"] == "草稿箱"
    stores = [call for call in fake_imap.calls if call[0] == "UID STORE"]
    assert ("UID STORE", "8", "+FLAGS", "\\Seen") in stores
    assert ("UID STORE", "8", "-FLAGS", "\\Seen") in stores
    assert ("UID STORE", "8", "+FLAGS", "\\Flagged") in stores
    assert ("UID STORE", "8", "-FLAGS", "\\Flagged") in stores
    appended = next(call for call in fake_imap.calls if call[0] == "APPEND")
    assert appended[1] == encode_mutf7("草稿箱")
    assert appended[2] == "\\Draft"
    raw = appended[3]
    assert b"Bcc: bcc@example.com" in raw
    assert b"In-Reply-To: <mid@example.com>" in raw
    assert b"Subject: Draft" in raw


def test_send_strips_bcc_and_rejects_header_injection(secret: str) -> None:
    fake = FakeImap()
    smtp = FakeSmtp()
    service = _service(fake, smtp, send_email=True, account_kwargs={"mode": "full"})
    result = service.send_email(
        "box",
        to="Ann <ann@example.com>",
        subject="Hi",
        body="body",
        bcc="hidden@example.com",
    )
    assert result["recipients"] == ["ann@example.com", "hidden@example.com"]
    message = smtp.messages[0]
    assert "Bcc" not in message
    assert secret not in repr(smtp.calls)
    for field, value in (
        ("subject", "Hi\r\nBcc: evil@example.com"),
        ("to", "ann@example.com\nBcc: evil@example.com"),
        ("cc", "cc@example.com\r\nX-Injected: 1"),
        ("bcc", "hidden@example.com\nX-Injected: 1"),
        ("in_reply_to", "<id>\nBcc: evil@example.com"),
    ):
        kwargs = {
            "account": "box",
            "to": "ann@example.com",
            "subject": "Hi",
            "body": "body",
        }
        kwargs[field] = value
        before = len(smtp.calls)
        with pytest.raises(ValidationError, match="header injection"):
            service.send_email(**kwargs)
        assert len(smtp.calls) == before
        with pytest.raises(ValidationError, match="header injection"):
            service.save_draft(**kwargs)


def test_permissions(secret: str) -> None:
    def assert_blocked(mode: str, method: str, kwargs: dict) -> None:
        fake = FakeImap()
        smtp = FakeSmtp()
        service = _service(
            fake,
            smtp,
            send_email=True,
            account_kwargs={"mode": mode},
        )
        with pytest.raises(PermissionDenied):
            getattr(service, method)(**kwargs)
        assert fake.calls == []
        assert smtp.calls == []

    draft_kwargs = {
        "account": "box",
        "to": "a@b.com",
        "subject": "s",
        "body": "b",
    }
    blocked = [
        ("readonly", "mark_read", {"account": "box", "folder": "INBOX", "uids": [1]}),
        ("readonly", "mark_unread", {"account": "box", "folder": "INBOX", "uids": [1]}),
        ("readonly", "flag", {"account": "box", "folder": "INBOX", "uids": [1]}),
        ("readonly", "move_to_trash", {"account": "box", "folder": "INBOX", "uids": [1]}),
        ("readonly", "save_draft", draft_kwargs),
        ("readonly", "send_email", draft_kwargs),
        ("draft", "send_email", draft_kwargs),
    ]
    for mode, method, kwargs in blocked:
        assert_blocked(mode, method, kwargs)

    fake = FakeImap()
    service = _service(fake, FakeSmtp(), send_email=False, account_kwargs={"mode": "full"})
    with pytest.raises(PermissionDenied, match="disabled"):
        service.send_email(**draft_kwargs)
    assert fake.calls == []


def test_folder_override_is_used(secret: str) -> None:
    fake = FakeImap()
    fake.mailboxes.append(MailboxInfo("CustomTrash", frozenset()))
    account = make_account(mode="draft", folders=FolderOverrides(trash="CustomTrash"))
    config = make_config(account)
    service = MailService(
        config,
        imap_factory=lambda _account: fake,
        smtp_factory=lambda _a: FakeSmtp(),
    )
    result = service.move_to_trash("box", "INBOX", [1])
    assert result["trash"] == "CustomTrash"
    assert ("UID MOVE", "1", "CustomTrash") in fake.calls


def test_download_path_safety(secret: str, tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    fake = FakeImap()
    fake.messages[("INBOX", 3)] = sample_message(
        attachments=[("../../etc/passwd", b"secret-bytes", "application/pdf")]
    )
    service = _service(fake, FakeSmtp(), allowed_dir=allowed)
    saved = service.download_attachment("box", "INBOX", 3, 0, str(allowed))
    path = Path(saved["path"])
    assert path.parent == allowed
    assert path.name == "passwd"
    assert path.read_bytes() == b"secret-bytes"
    again = service.download_attachment("box", "INBOX", 3, 0, str(allowed))
    assert Path(again["path"]).name == "passwd-1"
    with pytest.raises(ValidationError, match="outside"):
        service.download_attachment("box", "INBOX", 3, 0, str(outside))
    with pytest.raises(ValidationError, match="outside"):
        service.download_attachment("box", "INBOX", 3, 0, "../outside")
    link = allowed / "evil.txt"
    link.symlink_to(outside / "pwned.txt")
    fake.messages[("INBOX", 4)] = sample_message(
        attachments=[("evil.txt", b"inside", "application/pdf")]
    )
    linked = service.download_attachment("box", "INBOX", 4, 0, str(allowed))
    written = Path(linked["path"])
    assert written.is_relative_to(allowed)
    assert not written.is_symlink()
    assert not (outside / "pwned.txt").exists()
    assert written.read_bytes() == b"inside"


def test_list_accounts_has_no_secrets(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    listed = _service(fake_imap, fake_smtp).list_accounts()
    assert listed["accounts"] == [
        {"id": "box", "address": "you@126.com", "provider": "126", "mode": "full"}
    ]
    assert secret not in str(listed)


def test_account_argument_accepts_id_or_address_without_migrating(
    secret: str, fake_imap: FakeImap, fake_smtp: FakeSmtp
) -> None:
    service = _service(fake_imap, fake_smtp)
    assert service.list_folders("box")["ok"] is True
    assert service.list_folders("BOX")["ok"] is True
    assert service.list_folders("You@126.com")["ok"] is True
    with pytest.raises(ValidationError, match="unknown account"):
        service.list_folders("missing@126.com")

    first = make_account(id="personal-126", address="you@126.com")
    second = make_account(id="other-126", address="YOU@126.com")
    shared = MailService(
        make_config(accounts=(first, second)),
        imap_factory=lambda _account: fake_imap,
        smtp_factory=lambda _account: fake_smtp,
    )
    with pytest.raises(ValidationError, match="对应多个账号"):
        shared.list_folders("you@126.com")
    assert shared.list_folders("personal-126")["account"] == "personal-126"
    assert shared.list_folders("OTHER-126")["account"] == "other-126"
    qq = make_account(id="qq", address="a@qq.com", provider="qq", requires_id=False)
    upper = make_account(id="QQ", address="b@qq.com", provider="qq", requires_id=False)
    mixed = make_config(accounts=(qq, upper))
    assert mixed.account("qq").id == "qq"
    assert mixed.account("QQ").id == "QQ"


def test_local_search_matches_gbk_extension_and_8bit_subject(secret: str) -> None:
    fake = FakeImap()
    encoded = "=?gb2312?B?" + base64.b64encode("朱镕基".encode("gbk")).decode("ascii") + "?="
    fake.messages[("INBOX", 8)] = (
        b"From: boss@example.com\r\nSubject: " + encoded.encode("ascii") + b"\r\n\r\nbody\r\n"
    )
    fake.messages[("INBOX", 3)] = (
        b"From: other@example.com\r\nSubject: " + "发票通知".encode("gbk") + b"\r\n\r\nbody\r\n"
    )
    service = _service(fake, FakeSmtp())
    found = service.search_messages("box", subject="镕")
    assert [item["subject"] for item in found["messages"]] == ["朱镕基"]
    eight_bit = service.search_messages("box", subject="发票")
    assert [item["uid"] for item in eight_bit["messages"]] == [3]


def test_local_keyword_scan_is_capped(secret: str) -> None:
    fake = FakeImap()
    blob = sample_message(subject="plain")
    for uid in range(1, 2001):
        fake.messages[("INBOX", uid)] = blob
    service = _service(fake, FakeSmtp())
    result = service.search_messages("box", subject="missing-keyword", limit=20)
    fetched: list[int] = []
    for call in fake.calls:
        if call[0] != "UID FETCH":
            continue
        assert "BODY.PEEK[]" not in call[2]
        assert "BODY.PEEK[HEADER.FIELDS" in call[2]
        assert "BODYSTRUCTURE" in call[2]
        fetched.extend(int(piece) for piece in call[1].split(","))
    assert len(fetched) == LOCAL_SCAN_LIMIT
    assert result["scan_truncated"] is True
    assert result["scanned"] == LOCAL_SCAN_LIMIT
    assert result["messages"] == []
    assert result["next_cursor"] == fetched[-1]
    assert result["uidvalidity"] == 1


def test_uidvalidity_mismatch_refuses_the_write(secret: str) -> None:
    fake = FakeImap()
    fake.uidvalidity = 11
    fake.messages[("INBOX", 4)] = sample_message()
    service = _service(fake, FakeSmtp(), account_kwargs={"mode": "draft"})
    listed = service.search_messages("box")
    assert listed["uidvalidity"] == 11
    fake.calls.clear()
    fake.uidvalidity = 99
    with pytest.raises(MailError, match="UIDVALIDITY"):
        service.move_to_trash("box", "INBOX", [4], uidvalidity=11)
    mutated = {"UID MOVE", "UID COPY", "UID STORE", "UID EXPUNGE"}
    assert not any(call[0] in mutated for call in fake.calls)
    service.mark_read("box", "INBOX", [4], uidvalidity=99)
    assert ("UID STORE", "4", "+FLAGS", "\\Seen") in fake.calls
