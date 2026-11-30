import pytest

from inkpost import __version__
from inkpost.auth import IMAP_CLIENT_ID, OAuth2Auth, PasswordAuth


def test_password_auth_repr_hides_secret() -> None:
    auth = PasswordAuth("super-secret")
    assert "super-secret" not in repr(auth)


def test_oauth2_is_not_implemented() -> None:
    auth = OAuth2Auth(access_token="tok-secret")
    assert "tok-secret" not in repr(auth)
    assert auth.mechanism == "XOAUTH2"
    with pytest.raises(NotImplementedError):
        auth.xoauth2_string("you@example.com")
    with pytest.raises(NotImplementedError):
        auth.imap_login(None, "you@example.com")  # type: ignore[arg-type]
    with pytest.raises(NotImplementedError):
        auth.smtp_login(None, "you@example.com")  # type: ignore[arg-type]


def test_imap_id_fields() -> None:
    fields = dict(IMAP_CLIENT_ID)
    assert set(fields) == {"name", "version", "vendor", "support-email"}
    assert fields["version"] == __version__
    assert all(fields.values())
