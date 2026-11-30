"""IMAP and SMTP login check used before an authorization code is stored."""

from __future__ import annotations

from collections.abc import Callable

from inkpost.auth import IMAP_CLIENT_ID, PasswordAuth
from inkpost.config import Account
from inkpost.errors import AuthFailed, InkpostError, MailError, ValidationError
from inkpost.imap_client import connect_imap
from inkpost.imap_proto import ImapConnection
from inkpost.safety import exception_text, reject_header_injection, scrub
from inkpost.smtp_client import SmtpConnection, connect_smtp


def probe_account(
    account: Account,
    password: str,
    *,
    imap_factory: Callable[[Account], ImapConnection] | None = None,
    smtp_factory: Callable[[Account], SmtpConnection] | None = None,
) -> None:
    """Log in over IMAP and SMTP. Save nothing. Raise if either login fails.

    Callers that pass factories can use a fake server. The default factories
    open real implicit-TLS connections and must not be used from tests.
    """
    if not isinstance(password, str) or password.strip() == "":
        raise ValidationError("authorization code is empty")
    if len(password) > 1024:
        raise ValidationError("authorization code is too long")
    reject_header_injection(password, "authorization code")
    connect_imap_fn = imap_factory or connect_imap
    connect_smtp_fn = smtp_factory or connect_smtp
    imap: ImapConnection | None = None
    smtp: SmtpConnection | None = None
    try:
        imap = connect_imap_fn(account)
        PasswordAuth(password).imap_login(imap, account.address)
        if account.requires_id:
            imap.id(IMAP_CLIENT_ID)
        smtp = connect_smtp_fn(account)
        PasswordAuth(password).smtp_login(smtp, account.address)
    except AuthFailed as exc:
        raise AuthFailed(scrub(exc.message, [password])) from None
    except InkpostError as exc:
        raise type(exc)(scrub(exc.message, [password])) from None
    except Exception as exc:
        raise MailError(scrub(exception_text(exc), [password])) from None
    finally:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass
        if smtp is not None:
            try:
                smtp.quit()
            except Exception:
                pass
