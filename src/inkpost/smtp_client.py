"""SMTP over implicit TLS (port 465)."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from inkpost.errors import AuthFailed, MailError
from inkpost.safety import exception_text


class SmtpConnection(Protocol):
    def login(self, username: str, password: str) -> None: ...

    def send_message(self, message: EmailMessage, from_addr: str, to_addrs: list[str]) -> None: ...

    def quit(self) -> None: ...


class SmtpSSLClient:
    def __init__(self, host: str, port: int, timeout: float = 30) -> None:
        try:
            self._smtp = smtplib.SMTP_SSL(
                host,
                port,
                timeout=timeout,
                context=_verified_tls_context(),
            )
        except OSError as exc:
            raise MailError("SMTP connection failed") from exc

    def login(self, username: str, password: str) -> None:
        try:
            self._smtp.login(username, password)
        except smtplib.SMTPAuthenticationError as exc:
            raise AuthFailed(exception_text(exc)) from None
        except smtplib.SMTPException as exc:
            raise MailError(exception_text(exc)) from None

    def send_message(self, message: EmailMessage, from_addr: str, to_addrs: list[str]) -> None:
        try:
            self._smtp.send_message(message, from_addr=from_addr, to_addrs=to_addrs)
        except smtplib.SMTPException as exc:
            raise MailError(exception_text(exc)) from None

    def quit(self) -> None:
        try:
            self._smtp.quit()
        except Exception:
            return


def connect_smtp(account: object) -> SmtpSSLClient:
    host = getattr(account, "smtp_host")
    port = getattr(account, "smtp_port")
    return SmtpSSLClient(host, port)


def _verified_tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context
