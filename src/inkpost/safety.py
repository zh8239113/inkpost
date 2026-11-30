"""Input checks that keep IMAP, SMTP, and attachment writes inside their bounds."""

from __future__ import annotations

import errno
import os
import re
from pathlib import Path

from inkpost.errors import ValidationError

_UID_MAX = 4_294_967_295
_FILENAME_MAX = 180


def scrub(text: str, secrets: list[str]) -> str:
    """Remove credential material from a message that may be returned to a client."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    cleaned = cleaned.strip()
    return cleaned or "mail command failed"


def exception_text(exc: BaseException) -> str:
    parts: list[str] = []
    for arg in exc.args:
        if isinstance(arg, bytes):
            parts.append(arg.decode("utf-8", "replace"))
        else:
            parts.append(str(arg))
    text = " ".join(part for part in parts if part).strip()
    return text or exc.__class__.__name__


def reject_header_injection(value: str, field: str) -> str:
    """Reject CR/LF (and NUL) so a header cannot grow extra fields."""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string")
    if "\r" in value or "\n" in value or "\x00" in value:
        raise ValidationError(f"{field} contains CR, LF, or NUL; rejected as header injection")
    return value


def require_int(value: object, name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise ValidationError(f"{name} must be between {minimum} and {maximum}")
    return value


def require_uid(value: object) -> int:
    return require_int(value, "uid", minimum=1, maximum=_UID_MAX)


def require_uids(values: object) -> list[int]:
    if not isinstance(values, list) or not values:
        raise ValidationError("uids must be a non-empty list of positive integers")
    return [require_uid(item) for item in values]


def format_uid_set(uids: list[int]) -> str:
    validated = require_uids(uids)
    return ",".join(str(uid) for uid in validated)


def validate_uid_set(uid_set: str) -> str:
    if not re.fullmatch(r"[1-9]\d*(,[1-9]\d*)*", uid_set):
        raise ValidationError("UID set must be positive integers separated by commas")
    for piece in uid_set.split(","):
        if int(piece) > _UID_MAX:
            raise ValidationError("UID is too large")
    return uid_set


def validate_folder(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("folder name is empty")
    if name != name.strip():
        raise ValidationError("folder name must not have leading or trailing whitespace")
    if any(ch in name for ch in "\r\n\x00"):
        raise ValidationError("folder name contains CR, LF, or NUL")
    if len(name) > 400:
        raise ValidationError("folder name is too long")
    return name


def quote_imap(value: str) -> str:
    """Quote an IMAP string. Rejects CR/LF so the atom cannot break the command."""
    reject_header_injection(value, "IMAP string")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def validate_fetch_items(items: str) -> str:
    """BODY without PEEK, and RFC822, both set ``\\Seen``. RFC822.SIZE does not."""
    upper = items.upper()
    without_size = re.sub(r"RFC822\.SIZE", "", upper)
    if "RFC822" in without_size:
        raise ValidationError("RFC822 fetch marks messages read")
    if "BODY.PEEK" not in upper:
        raise ValidationError("fetch must use BODY.PEEK so the message stays unread")
    residual = re.sub(r"BODY\.PEEK", "", items, flags=re.IGNORECASE)
    if re.search(r"BODY\[", residual, flags=re.IGNORECASE):
        raise ValidationError("fetch must use BODY.PEEK so the message stays unread")
    return items


def sanitize_filename(filename: str) -> str:
    """Reduce a MIME filename to a single path component."""
    if not isinstance(filename, str):
        raise ValidationError("attachment filename must be a string")
    name = filename.replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "")
    name = name.replace("\r", "").replace("\n", "")
    cleaned: list[str] = []
    for char in name:
        if char in "/\\:" or ord(char) < 32:
            cleaned.append("_")
        else:
            cleaned.append(char)
    name = "".join(cleaned).strip(" .")
    if name in {"", ".", ".."}:
        name = "attachment"
    if len(name) > _FILENAME_MAX:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 16:
            name = stem[: _FILENAME_MAX - len(ext) - 1] + "." + ext
        else:
            name = name[:_FILENAME_MAX]
    if name in {"", ".", ".."} or "/" in name or "\\" in name:
        name = "attachment"
    return name


def destination_path(allowed_dir: Path, dest_dir: str, filename: str) -> Path:
    """Resolve ``dest_dir`` / filename and refuse anything outside ``allowed_dir``."""
    if not isinstance(dest_dir, str) or not dest_dir.strip():
        raise ValidationError("dest_dir is required")
    root = allowed_dir.expanduser().resolve()
    raw = Path(dest_dir).expanduser()
    dest = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    if dest != root and root not in dest.parents:
        raise ValidationError("destination is outside the allowed directory")
    safe_name = sanitize_filename(filename)
    candidate = dest / safe_name
    if candidate.parent != dest:
        raise ValidationError("invalid attachment filename")
    return candidate


def write_exclusive(path: Path, data: bytes, allowed_dir: Path) -> Path:
    """Create a new file under ``allowed_dir``. Never overwrite and never follow a final symlink."""
    root = allowed_dir.expanduser().resolve()
    parent = path.parent.resolve()
    if parent != root and root not in parent.parents:
        raise ValidationError("destination is outside the allowed directory")
    parent.mkdir(parents=True, exist_ok=True)
    parent = path.parent.resolve()
    if parent != root and root not in parent.parents:
        raise ValidationError("destination is outside the allowed directory")

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    candidate = path
    for attempt in range(10_001):
        if candidate.parent.resolve() != parent:
            raise ValidationError("invalid attachment path")
        try:
            fd = os.open(candidate, flags, 0o600)
        except FileExistsError:
            candidate = path.with_name(f"{path.stem}-{attempt + 1}{path.suffix}")
            continue
        except OSError as exc:
            if exc.errno in {errno.EEXIST, errno.ELOOP}:
                candidate = path.with_name(f"{path.stem}-{attempt + 1}{path.suffix}")
                continue
            raise ValidationError("could not write attachment") from None
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except Exception:
            raise ValidationError("could not write attachment") from None
        resolved = candidate.resolve()
        if resolved.parent != root and root not in resolved.parents:
            candidate.unlink(missing_ok=True)
            raise ValidationError("destination is outside the allowed directory")
        return candidate
    raise ValidationError("could not allocate a unique filename")
