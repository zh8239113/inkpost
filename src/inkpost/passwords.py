"""Password and token hashes. The plaintext never goes into the hash string."""

from __future__ import annotations

import base64
import hashlib
import secrets

from inkpost.errors import ConfigError

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_MAX_PASSWORD = 256


def hash_password(password: str) -> str:
    if not isinstance(password, str) or password == "":
        raise ConfigError("admin password is empty")
    if len(password) > _MAX_PASSWORD:
        raise ConfigError("admin password is too long")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    derived_b64 = base64.b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${derived_b64}"


def verify_password(password: str, stored: str) -> bool:
    if not isinstance(password, str) or password == "" or len(password) > _MAX_PASSWORD:
        return False
    try:
        kind, n_text, r_text, p_text, salt_b64, derived_b64 = stored.split("$")
        if kind != "scrypt":
            return False
        n = int(n_text)
        r = int(r_text)
        p = int(p_text)
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(derived_b64, validate=True)
    except (ValueError, TypeError):
        return False
    if n < 2**14 or n > 2**20 or r < 1 or r > 32 or p < 1 or p > 8:
        return False
    if not salt or not expected:
        return False
    try:
        derived = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected)
        )
    except ValueError:
        return False
    return secrets.compare_digest(derived, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
