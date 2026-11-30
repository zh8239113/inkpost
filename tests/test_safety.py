from pathlib import Path

import pytest

from inkpost.errors import ValidationError
from inkpost.safety import (
    destination_path,
    format_uid_set,
    quote_imap,
    reject_header_injection,
    require_uids,
    sanitize_filename,
    scrub,
    validate_fetch_items,
    write_exclusive,
)


def test_header_injection_rejected() -> None:
    with pytest.raises(ValidationError, match="header injection"):
        reject_header_injection("Hi\r\nBcc: evil@example.com", "subject")
    with pytest.raises(ValidationError, match="header injection"):
        reject_header_injection("a@b.com\nCc: evil@example.com", "to")


def test_quote_escapes_and_rejects_newline() -> None:
    assert quote_imap('say "hi"') == '"say \\"hi\\""'
    with pytest.raises(ValidationError):
        quote_imap("bad\rline")


def test_uids_must_be_positive_ints() -> None:
    assert format_uid_set([2, 15]) == "2,15"
    for bad in (0, -1, True, "1", 1.5, None):
        with pytest.raises(ValidationError):
            require_uids([bad])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        require_uids([])


def test_fetch_must_peek() -> None:
    validate_fetch_items("(UID FLAGS BODY.PEEK[])")
    validate_fetch_items("(UID FLAGS BODY.PEEK[HEADER])")
    validate_fetch_items("(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
    with pytest.raises(ValidationError):
        validate_fetch_items("(BODY[HEADER])")
    with pytest.raises(ValidationError):
        validate_fetch_items("(RFC822)")
    with pytest.raises(ValidationError):
        validate_fetch_items("(RFC822.TEXT)")


def test_filename_strips_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\windows\\system.ini") == "system.ini"
    assert "/" not in sanitize_filename("a/../../x")
    assert "\x00" not in sanitize_filename("a\x00b.txt")
    assert sanitize_filename("..") == "attachment"


def test_destination_must_stay_inside_allowed(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    path = destination_path(allowed, str(allowed), "../../etc/passwd")
    assert path.parent == allowed
    assert path.name == "passwd"
    with pytest.raises(ValidationError, match="outside"):
        destination_path(allowed, str(outside), "a.txt")
    with pytest.raises(ValidationError, match="outside"):
        destination_path(allowed, "../outside", "a.txt")


def test_write_never_overwrites_and_ignores_symlink(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "pwned.txt"
    link = allowed / "evil.txt"
    link.symlink_to(target)
    first = destination_path(allowed, str(allowed), "evil.txt")
    written = write_exclusive(first, b"safe", allowed)
    assert written.parent == allowed
    assert written.name != "evil.txt" or not written.is_symlink()
    assert written.read_bytes() == b"safe"
    assert not target.exists()
    again = write_exclusive(destination_path(allowed, str(allowed), "note.txt"), b"one", allowed)
    second = write_exclusive(destination_path(allowed, str(allowed), "note.txt"), b"two", allowed)
    assert again.read_bytes() == b"one"
    assert second.name == "note-1.txt"
    assert second.read_bytes() == b"two"


def test_scrub_removes_secret() -> None:
    assert "s3cret-value" not in scrub("login failed for s3cret-value", ["s3cret-value"])
