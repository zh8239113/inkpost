import io
from pathlib import Path

import pytest

from inkpost.cli import build_parser, main
from inkpost.errors import AuthFailed
from inkpost.server import build_server
from inkpost.vault import DataStore


def _config(path: Path) -> Path:
    target = path / "config.toml"
    target.write_text(
        """
[[accounts]]
id = "box"
provider = "qq"
address = "you@qq.com"
password_env = "INKPOST_QQ_PASSWORD"
mode = "readonly"
""",
        encoding="utf-8",
    )
    return target


def test_http_port_defaults_to_8000() -> None:
    args = build_parser().parse_args(["serve", "--transport", "http", "--config", "x"])
    assert args.port == 8000
    console = build_parser().parse_args(["console"])
    assert console.port == 8080


def test_http_transport_requires_a_verifier_and_stdio_does_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[object] = []
    real = build_server

    def spy(config, service=None, token_verifier=None):
        seen.append(token_verifier)
        return real(config, service=service, token_verifier=token_verifier)

    monkeypatch.delenv("INKPOST_PUBLIC_URL", raising=False)
    monkeypatch.delenv("INKPOST_DATA_DIR", raising=False)
    monkeypatch.setattr("inkpost.cli.build_server", spy)
    monkeypatch.setattr("inkpost.server.MCPServer.run", lambda *args, **kwargs: None)
    config = _config(tmp_path)
    main(["serve", "--transport", "stdio", "--config", str(config)])
    main(["serve", "--transport", "http", "--port", "8000", "--config", str(config)])
    assert seen[0] is None
    assert seen[1] is not None


def test_account_add_prompts_without_echo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("inkpost.cli.getpass.getpass", lambda prompt="": "hidden-auth-code")

    def probe(account, password, **kwargs):
        assert password == "hidden-auth-code"

    monkeypatch.setattr("inkpost.cli.probe_account", probe)
    main(
        [
            "account",
            "add",
            "--id",
            "box",
            "--provider",
            "qq",
            "--address",
            "you@qq.com",
            "--data-dir",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert "hidden-auth-code" not in captured.out
    assert "hidden-auth-code" not in captured.err
    store = DataStore.open(tmp_path)
    assert store.get_secret("box") == "hidden-auth-code"
    assert "hidden-auth-code" not in (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert b"hidden-auth-code" not in (tmp_path / "secrets.enc").read_bytes()


def test_account_add_from_stdin_can_skip_the_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("stdin-auth-code\n"))
    main(
        [
            "account",
            "add",
            "--id",
            "box",
            "--provider",
            "163",
            "--address",
            "you@163.com",
            "--mode",
            "draft",
            "--data-dir",
            str(tmp_path),
            "--password-stdin",
            "--no-test",
        ]
    )
    store = DataStore.open(tmp_path)
    assert store.get_secret("box") == "stdin-auth-code"
    assert store.record("box").mode == "draft"


def test_account_add_refuses_to_save_when_the_probe_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("inkpost.cli.getpass.getpass", lambda prompt="": "hidden-auth-code")

    def probe(account, password, **kwargs):
        raise AuthFailed(f"rejected {password}")

    monkeypatch.setattr("inkpost.cli.probe_account", probe)
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "account",
                "add",
                "--id",
                "box",
                "--provider",
                "qq",
                "--address",
                "you@qq.com",
                "--data-dir",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert "hidden-auth-code" not in captured.out + captured.err
    assert "rejected" in captured.err
    assert not (tmp_path / "accounts.json").exists()
