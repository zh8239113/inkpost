import asyncio

from inkpost.server import build_server
from inkpost.service import MailService
from tests.conftest import make_account, make_config
from tests.fakes import FakeImap, FakeSmtp


def _names(config, service=None) -> set[str]:
    server = build_server(config, service=service)
    tools = asyncio.run(server.list_tools())
    return {tool.name for tool in tools}


def test_send_email_is_not_registered_by_default() -> None:
    names = _names(make_config(send_email=False))
    assert "send_email" not in names
    assert {
        "list_accounts",
        "list_folders",
        "search_messages",
        "read_message",
        "download_attachment",
        "mark_read",
        "mark_unread",
        "flag",
        "move_to_trash",
        "save_draft",
    } <= names
    assert "delete" not in names
    assert "expunge" not in names


def test_send_email_is_registered_when_enabled() -> None:
    names = _names(make_config(send_email=True))
    assert "send_email" in names


def test_tool_errors_hide_unexpected_text() -> None:
    config = make_config()
    service = MailService(
        config,
        imap_factory=lambda _a: FakeImap(),
        smtp_factory=lambda _a: FakeSmtp(),
    )
    server = build_server(config, service=service)

    def boom() -> dict:
        raise RuntimeError("test-secret-value")

    service.list_accounts = boom  # type: ignore[method-assign]
    result = server._tool_manager.get_tool("list_accounts").fn()
    assert result == {"ok": False, "error": "internal error"}
    assert "test-secret-value" not in str(result)


def test_tool_returns_permission_error_without_secrets(monkeypatch) -> None:
    monkeypatch.setenv("INKPOST_TEST_PASSWORD", "test-secret-value")
    account = make_account(mode="readonly")
    config = make_config(account, send_email=True)
    service = MailService(
        config,
        imap_factory=lambda _a: FakeImap(),
        smtp_factory=lambda _a: FakeSmtp(),
    )
    server = build_server(config, service=service)
    result = server._tool_manager.get_tool("mark_read").fn(account="box", folder="INBOX", uids=[1])
    assert result["ok"] is False
    assert "test-secret-value" not in result["error"]
    assert "readonly" in result["error"]
