from pathlib import Path

import pytest

from inkpost.config import AppConfig, Features
from inkpost.console_pages import render_home
from inkpost.directory import AccountDirectory
from inkpost.errors import AuthFailed, ConfigError
from inkpost.service import MailService
from inkpost.vault import DataStore, build_account_record
from tests.conftest import make_config
from tests.fakes import FakeImap, FakeSmtp


def _store_with_account(tmp_path: Path, secret: str) -> DataStore:
    store = DataStore.open(tmp_path)
    store.save_account(
        build_account_record(
            account_id="box",
            provider="126",
            address="you@126.com",
            mode="readonly",
        ),
        secret,
    )
    return store


def _service(store: DataStore, fake: FakeImap, tmp_path: Path) -> MailService:
    config = AppConfig(accounts=(), features=Features(), allowed_dir=tmp_path)
    return MailService(
        config,
        imap_factory=lambda _account: fake,
        smtp_factory=lambda _account: FakeSmtp(),
        directory=AccountDirectory(config, store),
    )


def test_mail_service_uses_the_vault_authorization_code(tmp_path: Path) -> None:
    secret = "vault-auth-code"
    store = _store_with_account(tmp_path, secret)
    fake = FakeImap()
    seen: dict[str, str] = {}

    def login(username: str, password: str) -> None:
        seen["password"] = password
        FakeImap.login(fake, username, password)

    fake.login = login  # type: ignore[method-assign]
    service = _service(store, fake, tmp_path)
    result = service.list_folders("box")
    assert result["ok"] is True
    assert seen["password"] == secret
    assert service.list_folders("YOU@126.com")["account"] == "box"
    listed = service.list_accounts()
    assert secret not in str(listed)
    assert store.record("box").status == "ok"


def test_existing_console_id_still_resolves_by_id_and_address(tmp_path: Path) -> None:
    secret = "vault-auth-code"
    store = DataStore.open(tmp_path)
    store.save_account(
        build_account_record(
            account_id="personal-126",
            provider="126",
            address="you@126.com",
            mode="readonly",
        ),
        secret,
    )
    fake = FakeImap()
    service = _service(store, fake, tmp_path)
    assert service.list_folders("personal-126")["account"] == "personal-126"
    assert service.list_folders("You@126.com")["account"] == "personal-126"
    assert store.record("personal-126") is not None


def test_login_failure_during_use_marks_the_account_red(tmp_path: Path) -> None:
    secret = "vault-auth-code"
    store = _store_with_account(tmp_path, secret)
    fake = FakeImap()
    fake.login_error = f"LOGIN failed for {secret}"
    service = _service(store, fake, tmp_path)
    with pytest.raises(AuthFailed) as exc:
        service.list_folders("box")
    assert secret not in exc.value.message
    assert exc.value.__cause__ is None
    assert store.record("box").status == "auth_failed"
    page = render_home(
        csrf="csrf-token",
        accounts=store.records(),
        tokens=(),
        flashes=[],
        reveal=None,
        mcp_url="http://127.0.0.1:8000/mcp",
        send_email=True,
    )
    assert "is-failed" in page
    assert "授权失败" in page
    assert secret not in page


def test_config_and_console_ids_conflict(tmp_path: Path) -> None:
    store = _store_with_account(tmp_path, "vault-auth-code")
    directory = AccountDirectory(make_config(), store)
    with pytest.raises(ConfigError, match="duplicate") as exc:
        directory.accounts()
    assert "vault-auth-code" not in exc.value.message
