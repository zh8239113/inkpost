import base64
import os
import stat
from pathlib import Path

import pytest

from inkpost.errors import ConfigError, ValidationError
from inkpost.vault import DataStore, allocate_account_id, build_account_record, open_data_store


def _record():
    return build_account_record(
        account_id="box",
        provider="126",
        address="you@126.com",
        mode="readonly",
    )


def test_save_rejects_id_that_differs_only_by_case(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.save_account(
        build_account_record(account_id="qq", provider="qq", address="a@qq.com", mode="readonly"),
        "auth-code-value",
    )
    with pytest.raises(ValidationError, match="只差大小写"):
        store.save_account(
            build_account_record(
                account_id="QQ", provider="qq", address="b@qq.com", mode="readonly"
            ),
            "other-auth-code",
        )
    assert store.record("qq") is not None
    assert store.record("QQ") is None


def test_allocate_account_id_uses_provider_then_suffix() -> None:
    assert allocate_account_id("126", "you@126.com", set()) == "126"
    assert allocate_account_id("qq", "you@qq.com", {"qq"}) == "qq-2"
    assert allocate_account_id("qq", "you@qq.com", {"QQ", "qq-2"}) == "qq-3"
    assert allocate_account_id("custom", "you@Example.com", set()) == "example.com"
    assert allocate_account_id("126", "second@126.com", {"126", "126-2"}) == "126-3"


def test_generated_master_key_is_mode_600_and_round_trips(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    key_path = tmp_path / "master.key"
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert len(key_path.read_bytes()) == 32
    store.save_account(_record(), "auth-code-value")
    again = DataStore.open(tmp_path)
    assert again.get_secret("box") == "auth-code-value"
    encoded = (tmp_path / "secrets.enc").read_bytes()
    assert b"auth-code-value" not in encoded
    assert "auth-code-value" not in (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert stat.S_IMODE((tmp_path / "secrets.enc").stat().st_mode) == 0o600


def test_loose_master_key_is_refused(tmp_path: Path) -> None:
    DataStore.open(tmp_path)
    key = (tmp_path / "master.key").read_bytes()
    os.chmod(tmp_path / "master.key", 0o644)
    with pytest.raises(ConfigError, match="group or others") as exc:
        DataStore.open(tmp_path)
    assert key.decode("latin-1") not in exc.value.message
    assert exc.value.__cause__ is None


def test_env_master_key_is_not_written_and_wrong_key_fails(tmp_path: Path) -> None:
    key = os.urandom(32)
    env = {"INKPOST_MASTER_KEY": base64.b64encode(key).decode("ascii")}
    store = open_data_store(tmp_path, environ=env)
    assert not (tmp_path / "master.key").exists()
    store.save_account(_record(), "auth-code-value")
    again = open_data_store(tmp_path, environ=env)
    assert again.get_secret("box") == "auth-code-value"
    other = {"INKPOST_MASTER_KEY": base64.b64encode(os.urandom(32)).decode("ascii")}
    with pytest.raises(ConfigError, match="master key") as exc:
        open_data_store(tmp_path, environ=other)
    assert "auth-code-value" not in exc.value.message


def test_admin_password_keeps_surrounding_spaces(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("  spaced-password ")
    assert store.admin_password_ok("  spaced-password ")
    assert not store.admin_password_ok("spaced-password")
    text = (tmp_path / "admin.json").read_text(encoding="utf-8")
    assert "spaced-password" not in text


def test_status_write_is_skipped_when_unchanged(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.save_account(_record(), "auth-code-value")
    writes = 0
    original = store._write_records

    def counting(records):
        nonlocal writes
        writes += 1
        original(records)

    store._write_records = counting  # type: ignore[method-assign]
    store.set_status("box", "ok")
    assert writes == 0
    store.set_status("box", "auth_failed")
    assert writes == 1
    assert store.record("box").status == "auth_failed"


def test_admin_password_is_stored_as_a_hash(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    store.set_admin_password("console-admin-secret")
    text = (tmp_path / "admin.json").read_text(encoding="utf-8")
    assert "console-admin-secret" not in text
    assert "scrypt$" in text
    assert store.admin_password_ok("console-admin-secret")
    assert not store.admin_password_ok("wrong-password")


def test_token_plaintext_is_not_stored(tmp_path: Path) -> None:
    store = DataStore.open(tmp_path)
    info, token = store.issue_token("grok")
    assert token.startswith("ink_")
    assert info.prefix == token[:12]
    raw = (tmp_path / "tokens.json").read_text(encoding="utf-8")
    assert token not in raw
    assert store.authenticate_token(token) is not None
    assert store.authenticate_token(token + "x") is None
    assert store.revoke_token(info.id)
    assert store.authenticate_token(token) is None
