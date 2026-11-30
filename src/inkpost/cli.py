"""Command line: ``inkpost serve``."""

from __future__ import annotations

import argparse
import sys

from inkpost import __version__
from inkpost.config import load_config
from inkpost.errors import InkpostError
from inkpost.server import build_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="inkpost", description="Inkpost mail MCP server")
    parser.add_argument("--version", action="version", version=f"inkpost {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8800)
    serve.add_argument("--config", default="config.toml")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            _serve(args)
            return
    except InkpostError as exc:
        print(f"inkpost: {exc.message}", file=sys.stderr)
        raise SystemExit(2) from None
    parser.error(f"unknown command {args.command}")


def _serve(args: argparse.Namespace) -> None:
    if args.transport == "http" and not 1 <= args.port <= 65535:
        raise InkpostError("port must be between 1 and 65535")
    config = load_config(args.config)
    server = build_server(config)
    if args.transport == "http":
        server.run(
            "streamable-http",
            host=args.host,
            port=args.port,
            streamable_http_path="/mcp",
        )
        return
    server.run("stdio")
