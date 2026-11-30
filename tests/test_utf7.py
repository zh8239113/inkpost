from inkpost.utf7 import decode_mutf7, encode_mutf7


def test_rfc3501_example() -> None:
    original = "~peter/mail/台北/日本語"
    encoded = "~peter/mail/&U,BTFw-/&ZeVnLIqe-"
    assert encode_mutf7(original) == encoded
    assert decode_mutf7(encoded) == original


def test_ampersand_and_ascii() -> None:
    assert encode_mutf7("INBOX") == "INBOX"
    assert encode_mutf7("a&b") == "a&-b"
    assert decode_mutf7("a&-b") == "a&b"


def test_chinese_folder_roundtrip() -> None:
    for name in ("已删除", "草稿箱", "已发送", "垃圾邮件", "Deleted Messages"):
        assert decode_mutf7(encode_mutf7(name)) == name
        assert encode_mutf7(name).isascii()


def test_rejects_crlf() -> None:
    try:
        encode_mutf7("bad\nname")
    except ValueError:
        return
    raise AssertionError("expected ValueError")
