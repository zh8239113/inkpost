"""Authentication.

Stage 1 implements password (authorization-code) login. ``OAuth2Auth`` is the
XOAUTH2 extension point for Stage 2 Outlook and does not authenticate.
"""

from __future__ import annotations

from typing import Protocol

from inkpost import __version__
from inkpost.errors import ConfigError

# Sent with the IMAP ID command after LOGIN on NetEase. All four fields are required
# by the Stage 1 spec; without them 126/163 reject SELECT as "Unsafe Login".
IMAP_CLIENT_ID: tuple[tuple[str, str], ...] = (
    ("name", "Inkpost"),
    ("version", __version__),
    ("vendor", "inkpost"),
    ("support-email", "support@inkpost.local"),
)


class ImapLogin(Protocol):
    def login(self, username: str, password: str) -> None: ...


class SmtpLogin(Protocol):
    def login(self, username: str, password: str) -> None: ...


class Authenticator(Protocol):
    def imap_login(self, conn: ImapLogin, username: str) -> None: ...

    def smtp_login(self, smtp: SmtpLogin, username: str) -> None: ...


class PasswordAuth:
    """Plain LOGIN / SMTP AUTH using a secret that stays off the Account object."""

    def __init__(self, password: str) -> None:
        if not isinstance(password, str) or password == "":
            raise ConfigError("password is empty")
        self._password = password

    def imap_login(self, conn: ImapLogin, username: str) -> None:
        conn.login(username, self._password)

    def smtp_login(self, smtp: SmtpLogin, username: str) -> None:
        smtp.login(username, self._password)

    def __repr__(self) -> str:
        return "PasswordAuth(***)"


class OAuth2Auth:
    """XOAUTH2 placeholder. Constructing it does not perform a token exchange."""

    mechanism = "XOAUTH2"

    def __init__(self, access_token: str | None = None) -> None:
        self._access_token = access_token

    def xoauth2_string(self, username: str) -> str:
        raise NotImplementedError("XOAUTH2 authentication is not implemented (Stage 2 Outlook)")

    def imap_login(self, conn: ImapLogin, username: str) -> None:
        raise NotImplementedError("XOAUTH2 authentication is not implemented (Stage 2 Outlook)")

    def smtp_login(self, smtp: SmtpLogin, username: str) -> None:
        raise NotImplementedError("XOAUTH2 authentication is not implemented (Stage 2 Outlook)")

    def __repr__(self) -> str:
        return "OAuth2Auth(XOAUTH2, not implemented)"
