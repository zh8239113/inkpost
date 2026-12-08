from pathlib import Path

import pytest

from inkpost.cli import main


def _config(path: Path) -> Path:
    target = path / "config.toml"
    target.write_text(
        """
[features]
send_email = false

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


def test_stdio_and_http_transports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured: dict = {}

    def fake_run(self, transport: str = "stdio", **kwargs: object) -> None:
        captured["transport"] = transport
        captured["kwargs"] = kwargs

    monkeypatch.delenv("INKPOST_PUBLIC_URL", raising=False)
    monkeypatch.delenv("INKPOST_DATA_DIR", raising=False)
    monkeypatch.setattr("inkpost.server.MCPServer.run", fake_run)
    config = _config(tmp_path)
    main(["serve", "--transport", "stdio", "--config", str(config)])
    assert captured["transport"] == "stdio"
    main(
        [
            "serve",
            "--transport",
            "http",
            "--host",
            "127.0.0.1",
            "--port",
            "8800",
            "--config",
            str(config),
        ]
    )
    assert captured["transport"] == "streamable-http"
    assert captured["kwargs"]["host"] == "127.0.0.1"
    assert captured["kwargs"]["port"] == 8800
    assert captured["kwargs"]["streamable_http_path"] == "/mcp"


def test_missing_config_exits(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["serve", "--config", str(tmp_path / "missing.toml")])
    assert exc.value.code == 2


def test_console_cli_passes_oauth_enabled_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[bool | None] = []

    class FakeServer:
        def serve_forever(self) -> None:
            return

    class FakeConsoleApp:
        setup_code = None

        def __init__(self, store, **kwargs) -> None:
            seen.append(kwargs.get("oauth_enabled"))

        def make_server(self, host: str, port: int) -> FakeServer:
            return FakeServer()

    monkeypatch.setattr("inkpost.cli.ConsoleApp", FakeConsoleApp)
    monkeypatch.delenv("INKPOST_PUBLIC_URL", raising=False)
    config = _config(tmp_path)
    data_dir = tmp_path / "data"

    main(["console", "--data-dir", str(data_dir), "--config", str(config)])
    assert seen == [False]

    monkeypatch.setenv("INKPOST_PUBLIC_URL", "https://mail.example.com")
    main(["console", "--data-dir", str(data_dir), "--config", str(config)])
    assert seen == [False, True]
