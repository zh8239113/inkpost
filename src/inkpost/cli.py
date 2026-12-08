"""Command line: ``inkpost serve``, ``inkpost up``, ``inkpost console``, ``inkpost account add``."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from inkpost import __version__
from inkpost.config import Account, AppConfig, Features, load_config
from inkpost.console import ConsoleApp
from inkpost.directory import AccountDirectory
from inkpost.errors import InkpostError
from inkpost.mcpauth import DenyAllVerifier
from inkpost.oauth import (
    BEARER_ONLY_HINT,
    assemble_http,
    build_mcp_app,
    resolve_public_url,
    resolve_trusted_proxies,
    uvicorn_proxy_kwargs,
)
from inkpost.probe import probe_account
from inkpost.safety import reject_header_injection, scrub
from inkpost.server import build_server
from inkpost.service import MailService
from inkpost.vault import (
    allocate_account_id,
    apply_admin_env,
    build_account_record,
    open_data_store,
)

_DEFAULT_ALLOWED = Path("~/.config/inkpost/attachments")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="inkpost", description="Inkpost mail MCP server")
    parser.add_argument("--version", action="version", version=f"inkpost {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--config", default="config.toml")
    serve.add_argument(
        "--data-dir", default=None, help="console data directory; required for HTTP tokens"
    )

    console = sub.add_parser("console", help="run the account console")
    console.add_argument("--host", default="127.0.0.1")
    console.add_argument(
        "--console-host",
        default=None,
        help="console bind address; same role as --host, for example 0.0.0.0 or a LAN IP",
    )
    console.add_argument("--port", type=int, default=8080)
    console.add_argument("--mcp-host", default="127.0.0.1")
    console.add_argument("--mcp-port", type=int, default=8000)
    console.add_argument("--data-dir", default=None)
    console.add_argument("--config", default=None)
    console.add_argument(
        "--public",
        action="store_true",
        help="accept console connections from public source IPs (plain HTTP; your risk)",
    )

    up = sub.add_parser("up", help="run the console and MCP HTTP together")
    up.add_argument("--host", default="127.0.0.1", help="MCP bind address")
    up.add_argument("--port", type=int, default=8000, help="MCP port")
    up.add_argument("--console-host", default="127.0.0.1")
    up.add_argument("--console-port", type=int, default=8080)
    up.add_argument("--data-dir", default=None)
    up.add_argument("--config", default=None)
    up.add_argument(
        "--console-public",
        action="store_true",
        help="accept console connections from public source IPs (plain HTTP; your risk)",
    )

    account = sub.add_parser("account", help="manage console accounts")
    account_sub = account.add_subparsers(dest="account_command", required=True)
    add = account_sub.add_parser("add", help="store an authorization code")
    add.add_argument(
        "--id", default=None, help="optional; otherwise chosen from the provider or domain"
    )
    add.add_argument("--provider", required=True, choices=("126", "163", "qq", "custom"))
    add.add_argument("--address", required=True)
    add.add_argument("--mode", default="readonly", choices=("readonly", "draft", "full"))
    add.add_argument("--data-dir", default=None)
    add.add_argument("--config", default=None)
    add.add_argument("--imap-host", default=None)
    add.add_argument("--imap-port", type=int, default=None)
    add.add_argument("--smtp-host", default=None)
    add.add_argument("--smtp-port", type=int, default=None)
    add.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the authorization code from stdin instead of a hidden prompt",
    )
    add.add_argument(
        "--no-test",
        action="store_true",
        help="skip the IMAP/SMTP connectivity test",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            _serve(args)
            return
        if args.command == "console":
            _console(args)
            return
        if args.command == "up":
            _up(args)
            return
        if args.command == "account" and args.account_command == "add":
            _account_add(args)
            return
    except InkpostError as exc:
        print(f"inkpost: {exc.message}", file=sys.stderr)
        raise SystemExit(2) from None
    parser.error(f"unknown command {args.command}")


def _serve(args: argparse.Namespace) -> None:
    if args.transport == "http":
        _check_port(args.port)
    config = load_config(args.config)
    data_dir = resolve_data_dir(args.data_dir, home_default=False)
    if args.transport == "stdio":
        server = _mcp_server(config, data_dir)
        server.run("stdio")
        return
    if data_dir is None:
        print(
            "inkpost: no data dir; bearer tokens cannot be checked and every HTTP "
            "request is rejected. Pass --data-dir or set INKPOST_DATA_DIR.",
            file=sys.stderr,
        )
        server = build_server(config, token_verifier=DenyAllVerifier())
        public_url = None
    else:
        server, public_url = _http_server(config, data_dir)
    _run_http(server, args.host, args.port, public_url, resolve_trusted_proxies(config))


def _console(args: argparse.Namespace) -> None:
    _check_port(args.port)
    host = args.console_host or args.host
    config = _optional_config(args.config)
    store = open_data_store(_required_data_dir(args.data_dir))
    if apply_admin_env(store):
        print("inkpost: admin password loaded from the environment", file=sys.stderr)
    app = ConsoleApp(
        store,
        reserved_ids=lambda: {item.id for item in config.accounts},
        reserved_accounts=lambda: config.accounts,
        allow_public=args.public,
        send_email=config.features.send_email,
        mcp_host=args.mcp_host,
        mcp_port=args.mcp_port,
        oauth_enabled=bool(resolve_public_url(config)),
    )
    _announce_console(host, args.port, store.admin_is_set(), app.setup_code)
    server = app.make_server(host, args.port)
    server.serve_forever()


def _up(args: argparse.Namespace) -> None:
    _check_port(args.port)
    _check_port(args.console_port)
    config = _optional_config(args.config)
    data_dir = _required_data_dir(args.data_dir)
    store = open_data_store(data_dir)
    if apply_admin_env(store):
        print("inkpost: admin password loaded from the environment", file=sys.stderr)
    directory = AccountDirectory(config, store)
    directory.accounts()
    service = MailService(config, directory=directory)
    mcp, public_url = assemble_http(config, service, store)
    app = ConsoleApp(
        store,
        reserved_ids=lambda: {item.id for item in config.accounts},
        reserved_accounts=lambda: config.accounts,
        allow_public=args.console_public,
        send_email=config.features.send_email,
        mcp_host=args.host,
        mcp_port=args.port,
        oauth_enabled=bool(public_url),
    )
    console = app.serve_in_thread(args.console_host, args.console_port)
    _announce_console(args.console_host, args.console_port, store.admin_is_set(), app.setup_code)
    print(f"inkpost: MCP http://{args.host}:{args.port}/mcp", file=sys.stderr)
    _announce_oauth(public_url)
    try:
        _run_http(mcp, args.host, args.port, public_url, resolve_trusted_proxies(config))
    finally:
        console.shutdown()
        console.server_close()


def _account_add(args: argparse.Namespace) -> None:
    code = ""
    try:
        code = _read_code(args)
        store = open_data_store(_required_data_dir(args.data_dir))
        taken = {item.id for item in store.records()}
        config_accounts: tuple[Account, ...] = ()
        if args.config:
            config = load_config(args.config)
            config_accounts = config.accounts
            taken.update(item.id for item in config_accounts)
        account_id = args.id or allocate_account_id(args.provider, args.address, taken)
        record = build_account_record(
            account_id=account_id,
            provider=args.provider,
            address=args.address,
            mode=args.mode,
            imap_host=args.imap_host,
            imap_port=args.imap_port,
            smtp_host=args.smtp_host,
            smtp_port=args.smtp_port,
        )
        for item in (*store.records(), *config_accounts):
            if item.id != record.id and item.address.casefold() == record.address.casefold():
                raise InkpostError(f"邮箱 {record.address} 已经添加过了（编号 {item.id}）")
        for item in config_accounts:
            if item.id != record.id and item.id.casefold() == record.id.casefold():
                raise InkpostError(f"编号 {record.id} 和已有的 {item.id} 只差大小写，请换一个")
        if any(item.id == record.id for item in config_accounts):
            raise InkpostError(f"编号 {record.id} 已在配置文件里")
        for item in store.records():
            if item.id != record.id and item.id.casefold() == record.id.casefold():
                raise InkpostError(f"编号 {record.id} 和已有的 {item.id} 只差大小写，请换一个")
        if store.record(record.id) is not None:
            raise InkpostError(f"编号 {record.id} 已经存在")
        if not args.no_test:
            probe_account(record.to_account(), code)
        store.save_account(record, code)
    except InkpostError as exc:
        raise type(exc)(scrub(exc.message, [code] if code else [])) from None
    print(f"saved account {record.id}", file=sys.stderr)


def _read_code(args: argparse.Namespace) -> str:
    if args.password_stdin:
        line = sys.stdin.readline()
        if line.endswith("\n"):
            line = line[:-1]
        if line.endswith("\r"):
            line = line[:-1]
        code = line
    else:
        code = getpass.getpass("Authorization code (input hidden): ")
    if code.strip() == "":
        raise InkpostError("authorization code is empty")
    if len(code) > 1024:
        raise InkpostError("authorization code is too long")
    reject_header_injection(code, "authorization code")
    return code


def _http_server(config: AppConfig, data_dir: Path):
    store = open_data_store(data_dir)
    apply_admin_env(store)
    directory = AccountDirectory(config, store)
    directory.accounts()
    service = MailService(config, directory=directory)
    server, public_url = assemble_http(config, service, store)
    _announce_oauth(public_url)
    return server, public_url


def _announce_oauth(public_url: str | None) -> None:
    if public_url:
        print(f"inkpost: OAuth issuer {public_url}", file=sys.stderr)
        print(f"inkpost: Grok / Cursor MCP URL {public_url}/mcp", file=sys.stderr)
        return
    print(f"inkpost: {BEARER_ONLY_HINT}", file=sys.stderr)


def _run_http(
    server,
    host: str,
    port: int,
    public_url: str | None,
    proxies: tuple[str, ...] = (),
) -> None:
    if public_url is None:
        server.run(
            "streamable-http",
            host=host,
            port=port,
            streamable_http_path="/mcp",
        )
        return
    import uvicorn

    app = build_mcp_app(server, public_url=public_url, host=host)
    uvicorn.run(app, host=host, port=port, **uvicorn_proxy_kwargs(proxies))


def _mcp_server(config: AppConfig, data_dir: Path | None):
    if data_dir is None:
        return build_server(config)
    store = open_data_store(data_dir)
    apply_admin_env(store)
    directory = AccountDirectory(config, store)
    directory.accounts()
    service = MailService(config, directory=directory)
    return build_server(config, service=service)


def _optional_config(path: str | None) -> AppConfig:
    if not path:
        return AppConfig(accounts=(), features=Features(), allowed_dir=_DEFAULT_ALLOWED)
    return load_config(path)


def resolve_data_dir(explicit: str | None, *, home_default: bool) -> Path | None:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("INKPOST_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if home_default:
        return Path.home() / ".local" / "share" / "inkpost"
    return None


def _required_data_dir(explicit: str | None) -> Path:
    path = resolve_data_dir(explicit, home_default=True)
    assert path is not None
    return path


def _check_port(port: int) -> None:
    if not 1 <= port <= 65535:
        raise InkpostError("port must be between 1 and 65535")


def _announce_console(
    host: str, port: int, admin_ready: bool, setup_code: str | None = None
) -> None:
    print(f"inkpost: console http://{host}:{port}/", file=sys.stderr)
    if host in {"0.0.0.0", "::"}:
        print(
            "inkpost: open http://<this-machine-LAN-IP>:"
            f"{port}/ from a private network. Publishing this port on the "
            "public internet sends the admin password over plain HTTP.",
            file=sys.stderr,
        )
    if setup_code:
        print(f"inkpost: one-time setup code: {setup_code}", file=sys.stderr)
        print(
            "inkpost: type that code on the setup page. It is not shown in the browser.",
            file=sys.stderr,
        )
    elif not admin_ready:
        print("inkpost: set an admin password on the first page", file=sys.stderr)
    print(
        "inkpost: 只给 MCP 端口做反向代理，不要反代控制台端口。",
        file=sys.stderr,
    )
