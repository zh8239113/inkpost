"""Turn MIME messages into plain text and safe outgoing messages."""

from __future__ import annotations

import re
from email import policy
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, getaddresses
from html.parser import HTMLParser

from inkpost.errors import ValidationError
from inkpost.safety import reject_header_injection

_CHARSET_FALLBACKS = ("utf-8", "gb18030", "gbk", "gb2312", "latin-1")
_GB18030_ALIASES = {
    "gb2312",
    "gbk",
    "x-gbk",
    "cp936",
    "ms936",
    "gb18030",
    "gb-2312",
    "csgb2312",
}
_BODY_TYPES = {"text/plain", "text/html"}
_SURROGATE_MIN = 0xDC80
_SURROGATE_MAX = 0xDCFF


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skip += 1
        if tag in {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "blockquote"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        rough = re.sub(r"(?is)<(script|style)\b.*?>.*?</\1>", " ", html)
        rough = re.sub(r"(?s)<[^>]+>", " ", rough)
        return re.sub(r"\s+", " ", rough).strip()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def decode_bytes(payload: bytes, charset: str | None) -> str:
    tried: set[str] = set()
    charsets: list[str] = []
    normalized = _charset_name(charset)
    if normalized:
        charsets.append(normalized)
    charsets.extend(_CHARSET_FALLBACKS)
    for name in charsets:
        key = name.lower().replace("_", "-")
        if key in tried:
            continue
        tried.add(key)
        try:
            return payload.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace")


def decode_header_value(value: str) -> str:
    """Decode one header value, including raw 8-bit GBK and mislabeled gb2312."""
    restored = _restore_8bit(value)
    try:
        parts = decode_header(restored)
    except (ValueError, LookupError, UnicodeError):
        return restored.replace("\x00", "")
    out: list[str] = []
    for data, charset in parts:
        if isinstance(data, bytes):
            out.append(decode_bytes(data, charset))
        else:
            out.append(_restore_8bit(data))
    return "".join(out).replace("\x00", "")


def decode_rfc2047(value: str | None) -> str:
    if not value:
        return ""
    return decode_header_value(value)


def parse_message(raw: bytes) -> EmailMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if not isinstance(message, EmailMessage):
        raise ValidationError("message could not be parsed")
    return message


def header_text(message: EmailMessage, name: str) -> str:
    raw = _raw_header(message, name)
    if raw is None:
        value = message.get(name)
        if value is None:
            return ""
        raw = str(value)
    return decode_header_value(raw)


def part_filename(part: EmailMessage) -> str:
    """Filename from the raw disposition/type headers, not policy.default's replacement chars."""
    for header_name, param in (("content-disposition", "filename"), ("content-type", "name")):
        raw = _raw_header(part, header_name)
        if not raw:
            continue
        found = _header_param(_restore_8bit(raw), param)
        if found:
            return decode_header_value(found)
    fallback = part.get_filename()
    if fallback:
        return decode_header_value(str(fallback))
    return ""


def part_text(part: EmailMessage) -> str:
    payload = part.get_payload(decode=True)
    if isinstance(payload, bytes):
        return decode_bytes(payload, part.get_content_charset()).replace("\x00", "")
    raw = part.get_payload()
    if isinstance(raw, str):
        return raw.replace("\x00", "")
    return ""


def body_text(message: EmailMessage) -> str:
    plain: str | None = None
    html: str | None = None
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if (part.get_content_disposition() or "").lower() == "attachment":
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain" and plain is None:
                plain = part_text(part)
            elif ctype == "text/html" and html is None:
                html = part_text(part)
    elif message.get_content_type() == "text/html":
        html = part_text(message)
    else:
        plain = part_text(message)
    if plain and plain.strip():
        return plain.strip()
    if html:
        return html_to_text(html)
    return (plain or "").strip()


def iter_attachments(message: EmailMessage) -> list[tuple[int, EmailMessage]]:
    found: list[tuple[int, EmailMessage]] = []
    index = 0
    for part in message.walk():
        if part.is_multipart():
            continue
        if _is_attachment(part):
            found.append((index, part))
            index += 1
    return found


def attachment_meta(part: EmailMessage, index: int) -> dict[str, object]:
    payload = part.get_payload(decode=True) or b""
    if not isinstance(payload, bytes):
        payload = b""
    filename = part_filename(part)
    return {
        "index": index,
        "filename": filename or f"attachment-{index}",
        "size": len(payload),
        "content_type": part.get_content_type(),
    }


def _is_attachment(part: EmailMessage) -> bool:
    disposition = (part.get_content_disposition() or "").lower()
    filename = part.get_filename()
    ctype = part.get_content_type()
    if disposition == "attachment":
        return True
    inline_file = filename and disposition == "inline"
    if inline_file and part.get_content_maintype() not in {"text", "multipart"}:
        return True
    if filename and disposition != "inline" and ctype not in _BODY_TYPES:
        return True
    return False


def build_message(
    *,
    from_addr: str,
    to: str,
    subject: str,
    body: str,
    cc: str | None = None,
    bcc: str | None = None,
    in_reply_to: str | None = None,
    keep_bcc: bool,
) -> tuple[EmailMessage, list[str]]:
    """Build a text/plain message. ``keep_bcc`` is for drafts; SMTP send strips Bcc."""
    reject_header_injection(from_addr, "from")
    reject_header_injection(to, "to")
    reject_header_injection(subject, "subject")
    if cc:
        reject_header_injection(cc, "cc")
    if bcc:
        reject_header_injection(bcc, "bcc")
    if in_reply_to:
        reject_header_injection(in_reply_to, "in_reply_to")
    if not isinstance(body, str):
        raise ValidationError("body must be a string")
    if "\x00" in body:
        raise ValidationError("body contains NUL")
    if not to.strip():
        raise ValidationError("to is required")
    recipients = recipient_addresses(to, cc, bcc)
    message = EmailMessage()
    message["From"] = from_addr
    message["To"] = to.strip()
    if cc and cc.strip():
        message["Cc"] = cc.strip()
    if keep_bcc and bcc and bcc.strip():
        message["Bcc"] = bcc.strip()
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    if in_reply_to and in_reply_to.strip():
        message["In-Reply-To"] = in_reply_to.strip()
        message["References"] = in_reply_to.strip()
    message.set_content(body, charset="utf-8")
    return message, recipients


def recipient_addresses(*headers: str | None) -> list[str]:
    present = [header for header in headers if header and header.strip()]
    if not present:
        raise ValidationError("at least one recipient is required")
    for header in present:
        reject_header_injection(header, "recipient")
    addresses: list[str] = []
    for _display, addr in getaddresses(present):
        if not addr or "@" not in addr or any(ch in addr for ch in " \t\r\n"):
            raise ValidationError("invalid recipient address")
        addresses.append(addr)
    if not addresses:
        raise ValidationError("at least one recipient is required")
    return addresses


def _charset_name(charset: str | None) -> str | None:
    if not charset:
        return None
    key = charset.strip().lower().replace("_", "-")
    if key in _GB18030_ALIASES:
        return "gb18030"
    return charset


def _raw_header(message: EmailMessage, name: str) -> str | None:
    raw_items = getattr(message, "raw_items", None)
    if raw_items is None:
        return None
    wanted = name.lower()
    values = [value for key, value in raw_items() if str(key).lower() == wanted]
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return ", ".join(values)


def _has_surrogates(value: str) -> bool:
    return any(_SURROGATE_MIN <= ord(char) <= _SURROGATE_MAX for char in value)


def _restore_8bit(value: str) -> str:
    """Turn surrogateescape 8-bit header text back into Unicode.

    GBK uses ASCII bytes inside multibyte characters (for example 「镕」), so the
    whole header is decoded together: UTF-8 first, then gb18030.
    """
    if not _has_surrogates(value):
        return value
    try:
        blob = value.encode("ascii", "surrogateescape")
    except UnicodeEncodeError:
        return value
    return decode_bytes(blob, None)


def _header_param(header_value: str, name: str) -> str | None:
    pattern = rf"""(?i)(?:^|;)\s*{name}\s*=\s*(?:"([^"]*)"|([^;\s]+))"""
    match = re.search(pattern, header_value)
    if not match:
        return None
    return match.group(1) if match.group(1) is not None else match.group(2)
