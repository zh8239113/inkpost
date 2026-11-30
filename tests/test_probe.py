from inkpost.auth import IMAP_CLIENT_ID
from inkpost.errors import AuthFailed
from inkpost.probe import probe_account
from inkpost.vault import build_account_record
from tests.fakes import FakeImap, FakeSmtp


def test_probe_logs_into_fake_imap_and_smtp() -> None:
    imap = FakeImap()
    smtp = FakeSmtp()
    seen: dict[str, str] = {}

    def imap_login(username: str, password: str) -> None:
        seen["imap"] = password
        FakeImap.login(imap, username, password)

    def smtp_login(username: str, password: str) -> None:
        seen["smtp"] = password
        FakeSmtp.login(smtp, username, password)

    imap.login = imap_login  # type: ignore[method-assign]
    smtp.login = smtp_login  # type: ignore[method-assign]
    account = build_account_record(
        account_id="box",
        provider="126",
        address="you@126.com",
        mode="readonly",
    ).to_account()
    probe_account(
        account,
        "auth-code-value",
        imap_factory=lambda _account: imap,
        smtp_factory=lambda _account: smtp,
    )
    assert seen == {"imap": "auth-code-value", "smtp": "auth-code-value"}
    assert ("ID", tuple(IMAP_CLIENT_ID)) in imap.calls
    assert ("LOGIN", "you@126.com") in smtp.calls


def test_probe_stops_before_smtp_when_imap_rejects_the_code() -> None:
    imap = FakeImap()
    imap.login_error = "LOGIN failed for auth-code-value"
    called = False

    def smtp_factory(_account: object) -> FakeSmtp:
        nonlocal called
        called = True
        return FakeSmtp()

    account = build_account_record(
        account_id="box",
        provider="qq",
        address="you@qq.com",
        mode="draft",
    ).to_account()
    try:
        probe_account(
            account,
            "auth-code-value",
            imap_factory=lambda _account: imap,
            smtp_factory=smtp_factory,
        )
    except AuthFailed as exc:
        assert "auth-code-value" not in exc.message
        assert exc.__cause__ is None
    else:
        raise AssertionError("expected AuthFailed")
    assert not called
    assert not any(call[0] == "ID" for call in imap.calls)
