"""TLS contexts passed to IMAP and SMTP must verify certificates and hostnames."""

import imaplib
import smtplib
import ssl

from inkpost.imap_client import ImaplibConnection
from inkpost.smtp_client import SmtpSSLClient


def test_imap_ssl_requires_a_verified_context(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_imap(host, port, ssl_context=None, timeout=None, **_kwargs):
        seen["host"] = host
        seen["port"] = port
        seen["context"] = ssl_context
        return object()

    monkeypatch.setattr(imaplib, "IMAP4_SSL", fake_imap)
    ImaplibConnection.connect("imap.126.com", 993)
    context = seen["context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert seen["host"] == "imap.126.com"
    assert seen["port"] == 993


def test_smtp_ssl_requires_a_verified_context(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_smtp(host="", port=0, local_hostname=None, **kwargs):
        seen["host"] = host
        seen["port"] = port
        seen["context"] = kwargs.get("context")
        return object()

    monkeypatch.setattr(smtplib, "SMTP_SSL", fake_smtp)
    SmtpSSLClient("smtp.qq.com", 465)
    context = seen["context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert seen["host"] == "smtp.qq.com"
    assert seen["port"] == 465
