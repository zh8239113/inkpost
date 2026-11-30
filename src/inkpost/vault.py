"""Encrypted authorization codes and the on-disk console store.

The master key is 32 bytes from ``INKPOST_MASTER_KEY`` (standard base64),
``INKPOST_MASTER_KEY_FILE``, or ``{data_dir}/master.key``. The file created
here is mode 600. Authorization codes live only inside ``secrets.enc``.
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from inkpost.config import PRESETS, Account, FolderOverrides
from inkpost.errors import ConfigError, ValidationError
from inkpost.passwords import hash_password, hash_token, verify_password

_AAD = b"inkpost-secrets-v1"
_MAX_ACCOUNTS = 50
_MAX_TOKENS = 20
_MODES = ("readonly", "draft", "full")
_STATUSES = ("ok", "auth_failed", "unknown")


@dataclass(frozen=True)
class AccountRecord:
    id: str
    provider: str
    address: str
    mode: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    requires_id: bool
    local_keyword_search: bool
    status: str = "unknown"
    trash: str | None = None
    drafts: str | None = None
    sent: str | None = None
    junk: str | None = None

    def to_account(self) -> Account:
        return Account(
            id=self.id,
            provider=self.provider,
            address=self.address,
            mode=self.mode,
            password_env=None,
            password_file=None,
            imap_host=self.imap_host,
            imap_port=self.imap_port,
            smtp_host=self.smtp_host,
            smtp_port=self.smtp_port,
            requires_id=self.requires_id,
            local_keyword_search=self.local_keyword_search,
            folders=FolderOverrides(
                trash=self.trash,
                drafts=self.drafts,
                sent=self.sent,
                junk=self.junk,
            ),
            from_vault=True,
        )

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "provider": self.provider,
            "address": self.address,
            "mode": self.mode,
            "imap_host": self.imap_host,
            "imap_port": self.imap_port,
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "requires_id": self.requires_id,
            "local_keyword_search": self.local_keyword_search,
            "status": self.status,
            "trash": self.trash,
            "drafts": self.drafts,
            "sent": self.sent,
            "junk": self.junk,
        }


@dataclass(frozen=True)
class TokenInfo:
    id: str
    label: str
    prefix: str
    created: str


def allocate_account_id(provider: str, address: str, taken: set[str]) -> str:
    """Pick 126 / qq / a domain, then 126-2, 126-3 when that id is already used."""
    base = _id_base(provider, address)
    used = {item.casefold() for item in taken}
    candidate = base
    number = 2
    while candidate.casefold() in used:
        candidate = f"{base}-{number}"
        number += 1
        if number > 1000:
            raise ValidationError("无法分配账号编号")
    return candidate


def _id_base(provider: str, address: str) -> str:
    if provider in {"126", "163", "qq"}:
        return provider
    domain = address.split("@", 1)[1].strip().lower() if "@" in address else ""
    cleaned = "".join(ch for ch in domain if ch.isalnum() or ch in "._-")
    return cleaned or "custom"


def build_account_record(
    *,
    account_id: str,
    provider: str,
    address: str,
    mode: str = "readonly",
    imap_host: str | None = None,
    imap_port: int | None = None,
    smtp_host: str | None = None,
    smtp_port: int | None = None,
    status: str = "ok",
) -> AccountRecord:
    account_id = _account_id(account_id)
    if provider not in PRESETS:
        raise ValidationError(f"provider must be one of {', '.join(PRESETS)}")
    address = _address(address)
    if mode not in _MODES:
        raise ValidationError(f"mode must be one of {', '.join(_MODES)}")
    if status not in _STATUSES:
        raise ValidationError("invalid account status")
    preset = PRESETS[provider]
    host_imap = _optional_host(imap_host, "imap_host") or preset.imap_host
    host_smtp = _optional_host(smtp_host, "smtp_host") or preset.smtp_host
    port_imap = _port(imap_port, preset.imap_port, "imap_port")
    port_smtp = _port(smtp_port, preset.smtp_port, "smtp_port")
    if provider != "custom":
        host_imap, port_imap = preset.imap_host, preset.imap_port
        host_smtp, port_smtp = preset.smtp_host, preset.smtp_port
    if not host_imap or not host_smtp:
        raise ValidationError("custom provider needs imap_host and smtp_host")
    return AccountRecord(
        id=account_id,
        provider=provider,
        address=address,
        mode=mode,
        imap_host=host_imap,
        imap_port=port_imap,
        smtp_host=host_smtp,
        smtp_port=port_smtp,
        requires_id=preset.requires_id,
        local_keyword_search=preset.local_keyword_search,
        status=status,
    )


def open_data_store(directory: Path, environ: Mapping[str, str] | None = None) -> DataStore:
    """Open the store, taking the master key from the environment when present."""
    env = os.environ if environ is None else environ
    key = master_key_from_env(env)
    return DataStore.open(directory, key=key)


def master_key_from_env(env: Mapping[str, str]) -> bytes | None:
    inline = env.get("INKPOST_MASTER_KEY", "").strip()
    file_name = env.get("INKPOST_MASTER_KEY_FILE", "").strip()
    if inline:
        return decode_master_key(inline)
    if file_name:
        return read_key_file(Path(file_name).expanduser())
    return None


def decode_master_key(text: str) -> bytes:
    try:
        data = base64.b64decode(text.strip(), validate=True)
    except Exception:
        raise ConfigError("INKPOST_MASTER_KEY must be standard base64 encoding 32 bytes") from None
    if len(data) != 32:
        raise ConfigError("INKPOST_MASTER_KEY must decode to 32 bytes")
    return data


def read_key_file(path: Path) -> bytes:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        blob = path.read_bytes()
    except OSError:
        raise ConfigError("master key file could not be read") from None
    if mode & 0o002:
        raise ConfigError("master key file must not be world-writable")
    if len(blob) == 32:
        return blob
    try:
        data = base64.b64decode(blob.decode("ascii").strip(), validate=True)
    except Exception:
        raise ConfigError("master key file must be 32 raw bytes or standard base64") from None
    if len(data) != 32:
        raise ConfigError("master key file must contain 32 bytes")
    return data


def apply_admin_env(store: DataStore, environ: Mapping[str, str] | None = None) -> bool:
    """Hash ``INKPOST_ADMIN_PASSWORD`` or ``INKPOST_ADMIN_PASSWORD_FILE`` when set.

    Returns True when an environment password was applied. The plaintext is not logged.
    """
    env = os.environ if environ is None else environ
    file_name = env.get("INKPOST_ADMIN_PASSWORD_FILE", "").strip()
    if file_name:
        path = Path(file_name).expanduser()
        try:
            password = path.read_text(encoding="utf-8").rstrip("\r\n")
        except OSError:
            raise ConfigError("admin password file could not be read") from None
        if password == "":
            raise ConfigError("admin password file is empty")
        _require_admin_password_length(password)
        store.set_admin_password(password)
        return True
    password = env.get("INKPOST_ADMIN_PASSWORD", "").rstrip("\r\n")
    if password == "":
        return False
    _require_admin_password_length(password)
    store.set_admin_password(password)
    return True


def _require_admin_password_length(password: str) -> None:
    if len(password) < 8 or len(password) > 256:
        raise ConfigError("admin password must be 8 to 256 characters")


class DataStore:
    """Accounts, admin hash, and MCP tokens under one directory."""

    def __init__(self, directory: Path, key: bytes) -> None:
        if len(key) != 32:
            raise ConfigError("master key must be 32 bytes")
        self.directory = directory
        self._key = key
        self._lock_fd = os.open(directory / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        os.fchmod(self._lock_fd, 0o600)

    def __repr__(self) -> str:
        return f"DataStore({str(self.directory)!r})"

    @classmethod
    def open(cls, directory: Path, key: bytes | None = None) -> DataStore:
        directory = directory.expanduser()
        created = not directory.exists()
        directory.mkdir(parents=True, exist_ok=True)
        if created:
            os.chmod(directory, 0o700)
        if key is None:
            key = _load_or_create_key(directory / "master.key")
        store = cls(directory, key)
        if (directory / "secrets.enc").is_file():
            store._read_secrets()
        return store

    def admin_is_set(self) -> bool:
        return self._admin_hash() is not None

    def set_admin_password(self, password: str) -> None:
        stored = hash_password(password)
        self._write_json(self.directory / "admin.json", {"version": 1, "password_hash": stored})

    def admin_password_ok(self, password: str) -> bool:
        stored = self._admin_hash()
        if stored is None:
            return False
        return verify_password(password, stored)

    def records(self) -> tuple[AccountRecord, ...]:
        with self._locked():
            return tuple(self._read_records())

    def record(self, account_id: str) -> AccountRecord | None:
        for item in self.records():
            if item.id == account_id:
                return item
        return None

    def account_models(self) -> tuple[Account, ...]:
        return tuple(item.to_account() for item in self.records())

    def save_account(self, record: AccountRecord, secret: str | None) -> None:
        if secret is not None and (not isinstance(secret, str) or secret.strip() == ""):
            raise ValidationError("authorization code is empty")
        with self._locked():
            current = self._read_records()
            secrets = self._read_secrets()
            exists = any(item.id == record.id for item in current)
            for item in current:
                if item.id != record.id and item.id.casefold() == record.id.casefold():
                    raise ValidationError(
                        f"编号 {record.id} 和已有的 {item.id} 只差大小写，请换一个"
                    )
            if not exists and secret is None:
                raise ConfigError(f"account {record.id} has no authorization code")
            if not exists and len(current) >= _MAX_ACCOUNTS:
                raise ValidationError("too many accounts")
            if secret is not None:
                secrets[record.id] = secret
                self._write_secrets(secrets)
            replaced = [record if item.id == record.id else item for item in current]
            if not exists:
                replaced.append(record)
            self._write_records(replaced)

    def delete_account(self, account_id: str) -> None:
        with self._locked():
            current = [item for item in self._read_records() if item.id != account_id]
            secrets = self._read_secrets()
            secrets.pop(account_id, None)
            self._write_records(current)
            self._write_secrets(secrets)

    def get_secret(self, account_id: str) -> str:
        with self._locked():
            secret = self._read_secrets().get(account_id)
        if not secret:
            raise ConfigError(f"account {account_id} has no stored authorization code")
        return secret

    def set_status(self, account_id: str, status: str) -> None:
        if status not in _STATUSES:
            raise ValidationError("invalid account status")
        with self._locked():
            current = self._read_records()
            updated: list[AccountRecord] = []
            found = False
            for item in current:
                if item.id == account_id:
                    if item.status == status:
                        return
                    found = True
                    updated.append(
                        AccountRecord(
                            id=item.id,
                            provider=item.provider,
                            address=item.address,
                            mode=item.mode,
                            imap_host=item.imap_host,
                            imap_port=item.imap_port,
                            smtp_host=item.smtp_host,
                            smtp_port=item.smtp_port,
                            requires_id=item.requires_id,
                            local_keyword_search=item.local_keyword_search,
                            status=status,
                            trash=item.trash,
                            drafts=item.drafts,
                            sent=item.sent,
                            junk=item.junk,
                        )
                    )
                else:
                    updated.append(item)
            if found:
                self._write_records(updated)

    def issue_token(self, label: str) -> tuple[TokenInfo, str]:
        cleaned = _token_label(label)
        with self._locked():
            current = self._read_tokens()
            if len(current) >= _MAX_TOKENS:
                raise ValidationError("too many tokens; revoke one first")
            token_id = secrets_token_id()
            plaintext = "ink_" + base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip(
                "="
            )
            created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            row = {
                "id": token_id,
                "label": cleaned,
                "prefix": plaintext[:12],
                "digest": hash_token(plaintext),
                "created": created,
            }
            current.append(row)
            self._write_json(self.directory / "tokens.json", {"version": 1, "tokens": current})
        info = TokenInfo(id=token_id, label=cleaned, prefix=plaintext[:12], created=created)
        return info, plaintext

    def tokens(self) -> tuple[TokenInfo, ...]:
        with self._locked():
            rows = self._read_tokens()
        return tuple(
            TokenInfo(
                id=str(row["id"]),
                label=str(row["label"]),
                prefix=str(row["prefix"]),
                created=str(row["created"]),
            )
            for row in rows
        )

    def revoke_token(self, token_id: str) -> bool:
        with self._locked():
            rows = self._read_tokens()
            kept = [row for row in rows if row.get("id") != token_id]
            if len(kept) == len(rows):
                return False
            self._write_json(self.directory / "tokens.json", {"version": 1, "tokens": kept})
        return True

    def authenticate_token(self, token: str) -> TokenInfo | None:
        if not isinstance(token, str) or token.strip() == "" or len(token) > 512:
            return None
        digest = hash_token(token)
        with self._locked():
            rows = self._read_tokens()
        found: dict[str, object] | None = None
        for row in rows:
            stored = row.get("digest")
            if not isinstance(stored, str) or len(stored) != len(digest):
                continue
            if secrets_compare(digest, stored):
                found = row
        if found is None:
            return None
        return TokenInfo(
            id=str(found["id"]),
            label=str(found["label"]),
            prefix=str(found["prefix"]),
            created=str(found["created"]),
        )

    @contextmanager
    def _locked(self) -> Iterator[None]:
        fcntl.flock(self._lock_fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)

    def _admin_hash(self) -> str | None:
        path = self.directory / "admin.json"
        if not path.is_file():
            return None
        data = self._read_json(path)
        value = data.get("password_hash")
        if not isinstance(value, str) or not value:
            raise ConfigError("admin password record is invalid")
        return value

    def _read_records(self) -> list[AccountRecord]:
        path = self.directory / "accounts.json"
        if not path.is_file():
            return []
        data = self._read_json(path)
        raw = data.get("accounts")
        if not isinstance(raw, list):
            raise ConfigError("account store is invalid")
        return [_record_from_json(item) for item in raw]

    def _write_records(self, records: list[AccountRecord]) -> None:
        self._write_json(
            self.directory / "accounts.json",
            {"version": 1, "accounts": [item.to_json() for item in records]},
        )

    def _read_secrets(self) -> dict[str, str]:
        path = self.directory / "secrets.enc"
        if not path.is_file():
            return {}
        try:
            blob = path.read_bytes()
        except OSError:
            raise ConfigError("secret store could not be read") from None
        payload = open_sealed(self._key, blob)
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise ConfigError("secret store is invalid") from None
        passwords = data.get("passwords") if isinstance(data, dict) else None
        if not isinstance(passwords, dict):
            raise ConfigError("secret store is invalid")
        cleaned: dict[str, str] = {}
        for key, value in passwords.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ConfigError("secret store is invalid")
            cleaned[key] = value
        return cleaned

    def _write_secrets(self, passwords: dict[str, str]) -> None:
        payload = json.dumps({"version": 1, "passwords": passwords}, ensure_ascii=False).encode(
            "utf-8"
        )
        _atomic_write(self.directory / "secrets.enc", seal(self._key, payload))

    def _read_tokens(self) -> list[dict[str, object]]:
        path = self.directory / "tokens.json"
        if not path.is_file():
            return []
        data = self._read_json(path)
        raw = data.get("tokens")
        if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
            raise ConfigError("token store is invalid")
        return raw

    def _read_json(self, path: Path) -> dict[str, object]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise ConfigError(f"{path.name} could not be read") from None
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ConfigError(f"{path.name} is not an Inkpost store")
        return data

    def _write_json(self, path: Path, payload: dict[str, object]) -> None:
        text = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write(path, text)


def seal(key: bytes, payload: bytes) -> bytes:
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, payload, _AAD)
    return b"INK1" + nonce + ciphertext


def open_sealed(key: bytes, blob: bytes) -> bytes:
    if len(blob) < 4 + 12 + 16 or not blob.startswith(b"INK1"):
        raise ConfigError("secret store is not an Inkpost vault")
    try:
        return AESGCM(key).decrypt(blob[4:16], blob[16:], _AAD)
    except Exception:
        raise ConfigError("secret store could not be opened with this master key") from None


def _load_or_create_key(path: Path) -> bytes:
    if path.exists():
        return _read_generated_key(path)
    key = os.urandom(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_generated_key(path)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, key)
        os.fsync(fd)
    finally:
        os.close(fd)
    _require_owner_only(path)
    return key


def _read_generated_key(path: Path) -> bytes:
    _require_owner_only(path)
    try:
        data = path.read_bytes()
    except OSError:
        raise ConfigError("master key file could not be read") from None
    if len(data) != 32:
        raise ConfigError("master key file is invalid")
    return data


def _require_owner_only(path: Path) -> None:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        raise ConfigError("master key file could not be read") from None
    if mode & 0o077:
        raise ConfigError("master.key must not be readable by group or others")


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _record_from_json(raw: object) -> AccountRecord:
    if not isinstance(raw, dict):
        raise ConfigError("account store is invalid")
    try:
        return AccountRecord(
            id=_account_id(raw.get("id")),
            provider=_provider(raw.get("provider")),
            address=_address(raw.get("address")),
            mode=_mode(raw.get("mode")),
            imap_host=_required_host(raw.get("imap_host"), "imap_host"),
            imap_port=_port(raw.get("imap_port"), None, "imap_port"),
            smtp_host=_required_host(raw.get("smtp_host"), "smtp_host"),
            smtp_port=_port(raw.get("smtp_port"), None, "smtp_port"),
            requires_id=_flag(raw.get("requires_id"), "requires_id"),
            local_keyword_search=_flag(raw.get("local_keyword_search"), "local_keyword_search"),
            status=_status(raw.get("status", "unknown")),
            trash=_optional_folder(raw.get("trash")),
            drafts=_optional_folder(raw.get("drafts")),
            sent=_optional_folder(raw.get("sent")),
            junk=_optional_folder(raw.get("junk")),
        )
    except ValidationError as exc:
        raise ConfigError(exc.message) from None


def _account_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("account id is required")
    text = value.strip()
    if any(ch in text for ch in "\r\n\x00"):
        raise ValidationError("account id contains CR, LF, or NUL")
    if len(text) > 200:
        raise ValidationError("account id is too long")
    if not text.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise ValidationError("account id must contain only letters, digits, '.', '_' or '-'")
    return text


def _address(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("address is required")
    text = value.strip()
    if "@" not in text or any(ch in text for ch in "\r\n\x00 "):
        raise ValidationError("address is not a bare email address")
    return text


def _provider(value: object) -> str:
    if not isinstance(value, str) or value not in PRESETS:
        raise ValidationError("provider is invalid")
    return value


def _mode(value: object) -> str:
    if not isinstance(value, str) or value not in _MODES:
        raise ValidationError("mode is invalid")
    return value


def _status(value: object) -> str:
    if not isinstance(value, str) or value not in _STATUSES:
        raise ValidationError("invalid account status")
    return value


def _optional_host(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    return _required_host(value, field)


def _required_host(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} is required")
    text = value.strip()
    if any(ch in text for ch in "\r\n\x00 /\\"):
        raise ValidationError(f"{field} is invalid")
    return text


def _port(value: object, default: int | None, field: str) -> int:
    if value is None:
        if default is None:
            raise ValidationError(f"{field} is required")
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValidationError(f"{field} must be a TCP port")
    return value


def _flag(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{field} must be a boolean")
    return value


def _optional_folder(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("folder override is invalid")
    if any(ch in value for ch in "\r\n\x00"):
        raise ValidationError("folder override is invalid")
    return value.strip()


def _token_label(value: str) -> str:
    if not isinstance(value, str):
        raise ValidationError("token label is invalid")
    text = value.strip() or "mcp"
    if len(text) > 40 or any(ord(ch) < 32 for ch in text):
        raise ValidationError("token label is invalid")
    return text


def secrets_token_id() -> str:
    import secrets

    return secrets.token_urlsafe(9)


def secrets_compare(left: str, right: str) -> bool:
    import secrets

    return secrets.compare_digest(left, right)
