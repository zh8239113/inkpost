import base64

from inkpost.mimeutil import (
    body_text,
    decode_bytes,
    decode_rfc2047,
    header_text,
    html_to_text,
    iter_attachments,
    parse_message,
    part_filename,
)
from tests.mailsamples import sample_message


def test_rfc2047_gb2312_subject() -> None:
    raw = base64.b64encode("发票通知".encode("gb2312")).decode("ascii")
    encoded = f"=?gb2312?B?{raw}?="
    assert decode_rfc2047(encoded) == "发票通知"


def test_gb18030_and_unknown_charset_fallbacks() -> None:
    assert decode_bytes("中文内容".encode("gb18030"), "gb18030") == "中文内容"
    assert decode_bytes("汉字".encode("gbk"), "not-a-charset") == "汉字"
    raw = (
        b"From: a@example.com\r\n"
        b"To: me@example.com\r\n"
        b"Subject: hi\r\n"
        b"Content-Type: text/plain; charset=not-a-charset\r\n"
        b"Content-Transfer-Encoding: 8bit\r\n"
        b"\r\n"
    ) + "汉字".encode("gb2312")
    assert body_text(parse_message(raw)) == "汉字"


def test_html_to_text_drops_script() -> None:
    html = "<p>Hi<br>there</p><script>evil()</script><style>p{}</style>"
    text = html_to_text(html)
    assert "Hi" in text
    assert "there" in text
    assert "evil" not in text
    assert "p{}" not in text
    message = parse_message(sample_message(body=None, html=html))
    rendered = body_text(message)
    assert "evil" not in rendered
    assert "Hi" in rendered


def _gbk_b64(text: str) -> str:
    return base64.b64encode(text.encode("gbk")).decode("ascii")


def test_gb2312_label_decodes_gbk_extension_character() -> None:
    encoded = f"=?gb2312?B?{_gbk_b64('朱镕基')}?="
    assert decode_rfc2047(encoded) == "朱镕基"
    assert decode_bytes("朱镕基".encode("gbk"), "gb2312") == "朱镕基"
    raw = (
        b"From: boss@example.com\r\n"
        b"To: me@example.com\r\n"
        b"Subject: " + encoded.encode("ascii") + b"\r\n"
        b"\r\n"
        b"body\r\n"
    )
    assert header_text(parse_message(raw), "subject") == "朱镕基"


def test_unencoded_8bit_gbk_header_and_filename() -> None:
    subject = "发票通知".encode("gbk")
    filename = "朱镕基.xls".encode("gbk")
    raw = (
        b"From: boss@example.com\r\n"
        b"To: me@example.com\r\n"
        b"Subject: " + subject + b"\r\n"
        b"Content-Type: application/vnd.ms-excel\r\n"
        b'Content-Disposition: attachment; filename="' + filename + b'"\r\n'
        b"\r\n"
        b"sheet"
    )
    message = parse_message(raw)
    assert header_text(message, "subject") == "发票通知"
    _index, part = iter_attachments(message)[0]
    assert part_filename(part) == "朱镕基.xls"
