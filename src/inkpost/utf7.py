"""IMAP modified UTF-7 (RFC 3501 §5.1.3)."""

from __future__ import annotations

import base64

_PRINTABLE_MAX = 0x7E
_PRINTABLE_MIN = 0x20


def encode_mutf7(text: str) -> str:
    """Encode a mailbox name as modified UTF-7."""
    if any(ch in text for ch in "\r\n\x00"):
        raise ValueError("mailbox name contains CR, LF, or NUL")
    out: list[str] = []
    chunk: list[str] = []

    def flush() -> None:
        if not chunk:
            return
        raw = "".join(chunk).encode("utf-16-be")
        encoded = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&" + encoded + "-")
        chunk.clear()

    for char in text:
        code = ord(char)
        if _PRINTABLE_MIN <= code <= _PRINTABLE_MAX and char != "&":
            flush()
            out.append(char)
        elif char == "&":
            flush()
            out.append("&-")
        else:
            chunk.append(char)
    flush()
    return "".join(out)


def decode_mutf7(text: str) -> str:
    """Decode a modified UTF-7 mailbox name."""
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "&":
            out.append(text[index])
            index += 1
            continue
        end = text.find("-", index)
        if end < 0:
            raise ValueError("modified UTF-7 shift is not terminated")
        token = text[index + 1 : end]
        if token == "":
            out.append("&")
        else:
            b64 = token.replace(",", "/")
            pad = (-len(b64)) % 4
            try:
                raw = base64.b64decode(b64 + ("=" * pad), validate=True)
                out.append(raw.decode("utf-16-be"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError("invalid modified UTF-7 mailbox name") from exc
        index = end + 1
    return "".join(out)
