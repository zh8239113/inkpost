"""Load Inkpost TOML configuration. Secrets are referenced, never stored."""

from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from inkpost.errors import ConfigError

_PROVIDERS = ("126", "163", "qq", "custom")
_MODES = ("readonly", "draft", "full")
_ROOT_KEYS = {"features", "attachments", "accounts", "server"}
_SERVER_KEYS = {"public_url", "trusted_proxies"}
_FEATURE_KEYS = {"send_email"}
_ATTACHMENT_KEYS = {"allowed_dir"}
_ACCOUNT_KEYS = {
    "id",
    "provider",
    "address",
    "mode",
    "password_env",
    "password_file",
    "imap_host",
    "imap_port",
    "smtp_host",
    "smtp_port",
    "requires_id",
    "local_keyword_search",
    "trash",
    "drafts",
    "sent",
    "junk",
}
_SECRET_KEYS = {"password", "passwd", "token", "secret", "authorization"}
_DEFAULT_ALLOWED = Path("~/.config/inkpost/attachments")


@dataclass(frozen=True)
class Preset:
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    requires_id: bool
    local_keyword_search: bool


PRESETS: dict[str, Preset] = {
    "126": Preset("imap.126.com", 993, "smtp.126.com", 465, True, True),
    "163": Preset("imap.163.com", 993, "smtp.163.com", 465, True, True),
    "qq": Preset("imap.qq.com", 993, "smtp.qq.com", 465, False, False),
    "custom": Preset("", 993, "", 465, False, False),
}


@dataclass(frozen=True)
class FolderOverrides:
    trash: str | None = None
    drafts: str | None = None
    sent: str | None = None
    junk: str | None = None


@dataclass(frozen=True)
class Features:
    send_email: bool = False


@dataclass(frozen=True)
class Account:
    id: str
    provider: str
    address: str
    mode: str
    password_env: str | None
    password_file: str | None
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    requires_id: bool
    local_keyword_search: bool
    folders: FolderOverrides = field(default_factory=FolderOverrides)
    from_vault: bool = False

    def __repr__(self) -> str:
        return (
            f"Account(id={self.id!r}, provider={self.provider!r}, "
            f"address={self.address!r}, mode={self.mode!r})"
        )


@dataclass(frozen=True)
class AppConfig:
    accounts: tuple[Account, ...]
    features: Features = field(default_factory=Features)
    allowed_dir: Path = _DEFAULT_ALLOWED
    public_url: str | None = None
    trusted_proxies: tuple[str, ...] = ()

    def account(self, account_id: str) -> Account:
        return resolve_account(self.accounts, account_id)


def resolve_account(accounts: tuple[Account, ...] | list[Account], query: str) -> Account:
    """Find an account by id or by full email address. Both comparisons ignore case.

    Existing ids are unchanged. If one address is shared by several accounts, say so
    and name the ids instead of picking one.
    """
    known = ", ".join(item.id for item in accounts) or "(none)"
    if not isinstance(query, str) or not query.strip():
        raise ConfigError(f"unknown account {query!r}; configured accounts: {known}")
    text = query.strip()
    if "@" in text:
        matches = [item for item in accounts if item.address.casefold() == text.casefold()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            ids = "、".join(item.id for item in matches)
            raise ConfigError(f"邮箱 {text} 对应多个账号（{ids}），请改用编号")
        raise ConfigError(f"unknown account {text!r}; configured accounts: {known}")
    exact = [item for item in accounts if item.id == text]
    if len(exact) == 1:
        return exact[0]
    matches = [item for item in accounts if item.id.casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = "、".join(item.id for item in matches)
        raise ConfigError(f"编号 {text} 对应多个账号（{ids}），请改用完整邮箱地址")
    raise ConfigError(f"unknown account {text!r}; configured accounts: {known}")


def resolve_password(account: Account) -> str:
    """Read the account secret from the environment or a file. Do not log the result."""
    if account.password_env:
        value = os.environ.get(account.password_env)
        if value is None or value.strip() == "":
            raise ConfigError(f"environment variable {account.password_env} is not set")
        return value.strip()
    if account.password_file:
        path = Path(account.password_file).expanduser()
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError:
            raise ConfigError("password file could not be read") from None
        if not value:
            raise ConfigError("password file is empty")
        return value
    raise ConfigError(f"account {account.id} has no password_env or password_file")


def load_config(path: str | Path) -> AppConfig:
    file = Path(path).expanduser()
    if not file.is_file():
        raise ConfigError(f"config file not found: {file}")
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid config: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError("config root must be a table")
    _reject_secret_keys(data, "config")
    _reject_unknown(data, _ROOT_KEYS, "config")

    features_raw = data.get("features", {})
    if not isinstance(features_raw, dict):
        raise ConfigError("features must be a table")
    _reject_unknown(features_raw, _FEATURE_KEYS, "features")
    send_email = _bool(features_raw, "send_email", False)

    attachments_raw = data.get("attachments", {})
    if not isinstance(attachments_raw, dict):
        raise ConfigError("attachments must be a table")
    _reject_unknown(attachments_raw, _ATTACHMENT_KEYS, "attachments")
    allowed_raw = attachments_raw.get("allowed_dir", str(_DEFAULT_ALLOWED))
    if not isinstance(allowed_raw, str) or not allowed_raw.strip():
        raise ConfigError("attachments.allowed_dir must be a path")
    allowed_dir = Path(allowed_raw).expanduser()
    public_url, trusted_proxies = _server_table(data.get("server"))

    accounts_raw = data.get("accounts")
    if not isinstance(accounts_raw, list) or not accounts_raw:
        raise ConfigError("at least one [[accounts]] entry is required")
    accounts: list[Account] = []
    seen: dict[str, str] = {}
    for index, entry in enumerate(accounts_raw):
        if not isinstance(entry, dict):
            raise ConfigError(f"accounts[{index}] must be a table")
        accounts.append(_account(entry, index))
        account_id = accounts[-1].id
        folded = account_id.casefold()
        if folded in seen:
            previous = seen[folded]
            if previous == account_id:
                raise ConfigError(f"duplicate account id {account_id!r}")
            raise ConfigError(f"编号 {account_id} 和已有的 {previous} 只差大小写，请换一个")
        seen[folded] = account_id
    return AppConfig(
        accounts=tuple(accounts),
        features=Features(send_email=send_email),
        allowed_dir=allowed_dir,
        public_url=public_url,
        trusted_proxies=trusted_proxies,
    )


def _server_table(raw: object) -> tuple[str | None, tuple[str, ...]]:
    if raw is None:
        return None, ()
    if not isinstance(raw, dict):
        raise ConfigError("server must be a table")
    _reject_unknown(raw, _SERVER_KEYS, "server")
    public_url = _text(raw, "public_url", "server") if "public_url" in raw else None
    return public_url, _proxy_list(raw.get("trusted_proxies"))


def parse_trusted_proxies(raw: str) -> tuple[str, ...]:
    """Parse a comma-separated proxy IP list. Empty means trust no forwarded headers."""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    return _proxy_list(parts)


def _proxy_list(raw: object) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        values = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        values = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ConfigError("server.trusted_proxies entries must be IP addresses")
            values.append(item.strip())
    else:
        raise ConfigError("server.trusted_proxies must be a list of IP addresses")
    for item in values:
        try:
            ipaddress.ip_address(item)
        except ValueError:
            raise ConfigError(f"server.trusted_proxies has invalid IP {item}") from None
    return tuple(values)


def _account(entry: dict[str, object], index: int) -> Account:
    where = f"accounts[{index}]"
    _reject_secret_keys(entry, where)
    _reject_unknown(entry, _ACCOUNT_KEYS, where)
    provider = _text(entry, "provider", where)
    if provider not in PRESETS:
        raise ConfigError(f"{where}.provider must be one of {', '.join(_PROVIDERS)}")
    preset = PRESETS[provider]
    account_id = _text(entry, "id", where)
    if not account_id.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise ConfigError(f"{where}.id must contain only letters, digits, '.', '_' or '-'")
    address = _text(entry, "address", where)
    if "@" not in address or any(ch in address for ch in "\r\n\x00 "):
        raise ConfigError(f"{where}.address is not a bare email address")
    mode = _text(entry, "mode", where) if "mode" in entry else "readonly"
    if mode not in _MODES:
        raise ConfigError(f"{where}.mode must be one of {', '.join(_MODES)}")
    password_env = _optional_text(entry, "password_env", where)
    password_file = _optional_text(entry, "password_file", where)
    if not password_env and not password_file:
        raise ConfigError(f"{where} needs password_env or password_file")
    if password_env and not password_env.replace("_", "").isalnum():
        raise ConfigError(f"{where}.password_env is not an environment variable name")
    imap_host = _optional_text(entry, "imap_host", where) or preset.imap_host
    smtp_host = _optional_text(entry, "smtp_host", where) or preset.smtp_host
    imap_port = _optional_port(entry, "imap_port", where, preset.imap_port)
    smtp_port = _optional_port(entry, "smtp_port", where, preset.smtp_port)
    if not imap_host or not smtp_host:
        raise ConfigError(f"{where} provider {provider!r} needs imap_host and smtp_host")
    folders = FolderOverrides(
        trash=_optional_text(entry, "trash", where),
        drafts=_optional_text(entry, "drafts", where),
        sent=_optional_text(entry, "sent", where),
        junk=_optional_text(entry, "junk", where),
    )
    return Account(
        id=account_id,
        provider=provider,
        address=address,
        mode=mode,
        password_env=password_env,
        password_file=password_file,
        imap_host=imap_host,
        imap_port=imap_port,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        requires_id=_optional_bool(entry, "requires_id", preset.requires_id),
        local_keyword_search=_optional_bool(
            entry, "local_keyword_search", preset.local_keyword_search
        ),
        folders=folders,
    )


def _reject_unknown(table: dict[str, object], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(f"{where} has unknown key {unknown[0]!r}")


def _reject_secret_keys(table: dict[str, object], where: str) -> None:
    for key in table:
        if key.lower() in _SECRET_KEYS:
            raise ConfigError(f"{where}.{key} is not allowed; use password_env or password_file")


def _text(table: dict[str, object], key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}.{key} is required")
    if any(ch in value for ch in "\r\n\x00"):
        raise ConfigError(f"{where}.{key} contains CR, LF, or NUL")
    return value.strip()


def _optional_text(table: dict[str, object], key: str, where: str) -> str | None:
    if key not in table:
        return None
    value = table[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}.{key} must be a non-empty string")
    if any(ch in value for ch in "\r\n\x00"):
        raise ConfigError(f"{where}.{key} contains CR, LF, or NUL")
    return value.strip()


def _bool(table: dict[str, object], key: str, default: bool) -> bool:
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be a boolean")
    return value


def _optional_bool(table: dict[str, object], key: str, default: bool) -> bool:
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be a boolean")
    return value


def _optional_port(table: dict[str, object], key: str, where: str, default: int) -> int:
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ConfigError(f"{where}.{key} must be a TCP port")
    return value
