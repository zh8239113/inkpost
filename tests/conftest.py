"""Shared fixtures. No test connects to a real mail server."""

from __future__ import annotations

from pathlib import Path

import pytest

from inkpost.config import Account, AppConfig, Features, FolderOverrides
from tests.fakes import FakeImap, FakeSmtp


def make_account(**overrides: object) -> Account:
    data: dict[str, object] = {
        "id": "box",
        "provider": "126",
        "address": "you@126.com",
        "mode": "full",
        "password_env": "INKPOST_TEST_PASSWORD",
        "password_file": None,
        "imap_host": "imap.126.com",
        "imap_port": 993,
        "smtp_host": "smtp.126.com",
        "smtp_port": 465,
        "requires_id": True,
        "local_keyword_search": True,
        "folders": FolderOverrides(),
    }
    data.update(overrides)
    return Account(**data)  # type: ignore[arg-type]


def make_config(
    account: Account | None = None,
    *,
    send_email: bool = False,
    allowed_dir: Path | None = None,
    accounts: tuple[Account, ...] | None = None,
) -> AppConfig:
    chosen = accounts if accounts is not None else (account or make_account(),)
    return AppConfig(
        accounts=chosen,
        features=Features(send_email=send_email),
        allowed_dir=allowed_dir or Path("/tmp/inkpost-attachments-unused"),
    )


@pytest.fixture
def secret(monkeypatch: pytest.MonkeyPatch) -> str:
    value = "test-secret-value"
    monkeypatch.setenv("INKPOST_TEST_PASSWORD", value)
    return value


@pytest.fixture
def fake_imap() -> FakeImap:
    return FakeImap()


@pytest.fixture
def fake_smtp() -> FakeSmtp:
    return FakeSmtp()
