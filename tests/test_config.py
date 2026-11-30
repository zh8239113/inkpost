from pathlib import Path

import pytest

from inkpost.config import load_config, resolve_password
from inkpost.errors import ConfigError
from tests.conftest import make_account


def test_example_config_has_presets_and_no_secrets() -> None:
    example = Path(__file__).resolve().parents[1] / "config.example.toml"
    cfg = load_config(example)
    assert cfg.features.send_email is False
    by_id = {item.id: item for item in cfg.accounts}
    netease = by_id["personal-126"]
    qq = by_id["personal-qq"]
    assert (netease.imap_host, netease.imap_port) == ("imap.126.com", 993)
    assert (netease.smtp_host, netease.smtp_port) == ("smtp.126.com", 465)
    assert netease.requires_id is True
    assert netease.local_keyword_search is True
    assert (qq.imap_host, qq.smtp_host) == ("imap.qq.com", "smtp.qq.com")
    assert qq.requires_id is False
    assert qq.local_keyword_search is False
    text = example.read_text(encoding="utf-8")
    assert "password =" not in text
    assert "password_env" in text


def test_163_preset_and_send_default(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[[accounts]]
id = "n"
provider = "163"
address = "you@163.com"
password_env = "INKPOST_163_PASSWORD"
""",
        encoding="utf-8",
    )
    cfg = load_config(path)
    account = cfg.accounts[0]
    assert account.mode == "readonly"
    assert cfg.features.send_email is False
    assert account.imap_host == "imap.163.com"
    assert account.smtp_host == "smtp.163.com"
    assert account.requires_id is True
    assert account.local_keyword_search is True


def test_rejects_inline_password_and_unknown_key(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[[accounts]]
id = "n"
provider = "qq"
address = "you@qq.com"
password = "nope"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="password_env"):
        load_config(path)


def test_custom_requires_hosts(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[[accounts]]
id = "n"
provider = "custom"
address = "you@example.com"
password_env = "INKPOST_CUSTOM_PASSWORD"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="imap_host"):
        load_config(path)


def test_duplicate_account_id(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[[accounts]]
id = "same"
provider = "qq"
address = "a@qq.com"
password_env = "A"

[[accounts]]
id = "same"
provider = "qq"
address = "b@qq.com"
password_env = "B"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="duplicate"):
        load_config(path)


def test_config_rejects_ids_that_differ_only_by_case(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[[accounts]]
id = "qq"
provider = "qq"
address = "a@qq.com"
password_env = "A"

[[accounts]]
id = "QQ"
provider = "qq"
address = "b@qq.com"
password_env = "B"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="只差大小写"):
        load_config(path)


def test_resolve_password_env_and_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account = make_account()
    with pytest.raises(ConfigError, match="INKPOST_TEST_PASSWORD"):
        resolve_password(account)
    monkeypatch.setenv("INKPOST_TEST_PASSWORD", "env-secret")
    assert resolve_password(account) == "env-secret"
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("file-secret\n", encoding="utf-8")
    from_file = make_account(password_env=None, password_file=str(secret_file))
    assert resolve_password(from_file) == "file-secret"
    missing = make_account(password_env=None, password_file=str(tmp_path / "missing"))
    with pytest.raises(ConfigError, match="could not be read") as exc:
        resolve_password(missing)
    assert "file-secret" not in exc.value.message


def test_real_config_is_gitignored() -> None:
    import subprocess

    root = Path(__file__).resolve().parents[1]
    ignored = subprocess.run(
        ["git", "check-ignore", "config.toml"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    example = subprocess.run(
        ["git", "check-ignore", "config.example.toml"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ignored.returncode == 0
    assert example.returncode != 0
    text = (root / ".gitignore").read_text(encoding="utf-8")
    assert ".venv/" in text
    assert ".env" in text
    assert "secrets/" in text
    for relative in (
        "data/master.key",
        "data/secrets.enc",
        ".env",
        "secrets/admin.txt",
        "master.key",
    ):
        result = subprocess.run(
            ["git", "check-ignore", relative],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, relative
