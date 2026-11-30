"""Build RFC822 bytes for fake mailboxes."""

from __future__ import annotations

from email.message import EmailMessage


def sample_message(
    *,
    subject: str = "Hello",
    sender: str = "Alice <alice@example.com>",
    body: str | None = "Hello body",
    html: str | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
    charset: str = "utf-8",
    subject_header: str | None = None,
) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "me@example.com"
    message["Date"] = "Mon, 30 Nov 2026 12:00:00 +0000"
    message["Subject"] = subject_header if subject_header is not None else subject
    if html is not None and body is None:
        message.set_content(html, subtype="html", charset=charset)
    else:
        message.set_content(body or "", charset=charset)
        if html is not None:
            message.add_alternative(html, subtype="html", charset=charset)
    for filename, data, ctype in attachments or []:
        maintype, subtype = ctype.split("/", 1)
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return message.as_bytes()
