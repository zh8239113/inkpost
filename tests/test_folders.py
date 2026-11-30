from inkpost.config import FolderOverrides
from inkpost.folders import assign_roles, display_role
from inkpost.imap_proto import MailboxInfo, parse_list_response
from inkpost.utf7 import encode_mutf7


def test_chinese_names_without_special_use() -> None:
    boxes = [
        MailboxInfo("INBOX", frozenset()),
        MailboxInfo("已删除", frozenset()),
        MailboxInfo("草稿箱", frozenset()),
        MailboxInfo("已发送", frozenset()),
        MailboxInfo("垃圾邮件", frozenset()),
    ]
    roles = assign_roles(boxes, FolderOverrides())
    assert roles["trash"] == "已删除"
    assert roles["drafts"] == "草稿箱"
    assert roles["sent"] == "已发送"
    assert roles["junk"] == "垃圾邮件"


def test_special_use_beats_name_probe() -> None:
    boxes = [
        MailboxInfo("已删除", frozenset()),
        MailboxInfo("TrashBin", frozenset({"\\Trash"})),
        MailboxInfo("Drafts", frozenset({"\\Drafts"})),
    ]
    roles = assign_roles(boxes, FolderOverrides())
    assert roles["trash"] == "TrashBin"
    assert roles["drafts"] == "Drafts"


def test_config_override_wins() -> None:
    boxes = [MailboxInfo("TrashBin", frozenset({"\\Trash"}))]
    roles = assign_roles(boxes, FolderOverrides(trash="已删除"))
    assert roles["trash"] == "已删除"


def test_special_use_flag_casefold() -> None:
    boxes = [MailboxInfo("Junk", frozenset({"\\junk"}))]
    assert assign_roles(boxes, FolderOverrides())["junk"] == "Junk"


def test_list_response_decodes_chinese_trash() -> None:
    encoded = encode_mutf7("已删除")
    line = f'(\\HasNoChildren \\Trash) "/" {encoded}'.encode()
    box = parse_list_response(line)
    assert box.name == "已删除"
    assert "\\Trash" in box.flags
    roles = assign_roles([box], FolderOverrides())
    assert roles["trash"] == "已删除"
    assert display_role(MailboxInfo("INBOX", frozenset({"\\Inbox"})), roles) == "inbox"


def test_quoted_list_name() -> None:
    box = parse_list_response(b'(\\Drafts) "/" "Drafts"')
    assert box.name == "Drafts"
    assert box.delimiter == "/"
