"""The tailscale-serve-mac command. Exit codes: 0 done or nothing to do, 1 refused or failed, 2 wrong arguments."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence

from uppercut_tailscale_serve_mac.serve import (
    AddResult,
    RemoveResult,
    ServePath,
    Tailscale,
    TailscaleServeError,
    WrongArgumentError,
    add_serve_path,
    free_https_port,
    get_serve_paths,
    remove_serve_path,
)


def _parser() -> argparse.ArgumentParser:
    common: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    common.add_argument("--executable", help="path of the tailscale program")
    common.add_argument("--socket", help="socket of the tailscaled to talk to, when it is not the usual one")
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="tailscale-serve-mac", description="Tailscale Serve path mappings, tailnet only."
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)

    command: argparse.ArgumentParser = commands.add_parser("add", parents=[common], help="map a path to a local target")
    command.add_argument("path")
    command.add_argument("target", help="such as http://127.0.0.1:8766/docs")
    command.add_argument("--https-port", type=int, default=443)
    command.add_argument("--require-root", metavar="TARGET", help="refuse unless / proxies to this target")
    command.add_argument("--force", action="store_true", help="replace a path that points somewhere else")
    command.add_argument("--what-if", action="store_true", help="only say what would be done")

    command = commands.add_parser("remove", parents=[common], help="remove one path")
    command.add_argument("path")
    command.add_argument("--target", help="refuse unless the path proxies to this target")
    command.add_argument("--https-port", type=int, default=443)
    command.add_argument("--allow-root", action="store_true", help="allow removing /")
    command.add_argument("--what-if", action="store_true", help="only say what would be done")

    command = commands.add_parser("list", parents=[common], help="list the paths")
    command.add_argument("path", nargs="?")
    command.add_argument("--https-port", type=int)

    command = commands.add_parser("free-port", parents=[common], help="the first port that Serve does not use")
    command.add_argument("first", type=int)
    command.add_argument("last", type=int)
    return parser


def _say(result: AddResult | RemoveResult, what_if: bool) -> str:
    where: str = f"{result.path} on port {result.https_port}"
    if isinstance(result, AddResult):
        where = f"{result.url or where} -> {result.target}"
    return f"{'What if: ' if what_if and result.action not in ('Unchanged', 'Absent') else ''}{result.action} {where}"


def _as_json(result: AddResult | RemoveResult | ServePath) -> Mapping[str, object]:
    """The property names of the PowerShell module's objects."""
    if isinstance(result, ServePath):
        return {
            "HostPort": result.host_port,
            "HttpsPort": result.https_port,
            "Mount": result.mount,
            "Kind": result.kind,
            "Target": result.target,
            "Url": result.url,
        }
    fields: dict[str, object] = {
        "Path": result.path,
        "HttpsPort": result.https_port,
        "Changed": result.changed,
        "Action": result.action,
    }
    if isinstance(result, AddResult):
        fields.update(Target=result.target, Url=result.url)
    return fields


def _run(options: argparse.Namespace) -> str:
    tailscale: Tailscale = Tailscale(executable=options.executable, socket=options.socket)
    if options.command == "list":
        paths: tuple[ServePath, ...] = get_serve_paths(options.path, https_port=options.https_port, tailscale=tailscale)
        if options.json:
            return json.dumps([_as_json(each) for each in paths], indent=2)
        return "\n".join(f"{each.url} {each.kind} {each.target or ''}".rstrip() for each in paths)
    if options.command == "free-port":
        port: int = free_https_port(range(options.first, options.last + 1), tailscale=tailscale)
        return json.dumps({"HttpsPort": port}) if options.json else str(port)
    result: AddResult | RemoveResult
    if options.command == "add":
        result = add_serve_path(
            options.path,
            options.target,
            https_port=options.https_port,
            require_root=options.require_root,
            force=options.force,
            what_if=options.what_if,
            tailscale=tailscale,
        )
    else:
        result = remove_serve_path(
            options.path,
            target=options.target,
            https_port=options.https_port,
            allow_root=options.allow_root,
            what_if=options.what_if,
            tailscale=tailscale,
        )
    return json.dumps(_as_json(result)) if options.json else _say(result, options.what_if)


def main(arguments: Sequence[str] | None = None) -> int:
    options: argparse.Namespace = _parser().parse_args(arguments)
    try:
        text: str = _run(options)
    except TailscaleServeError as error:
        print(f"tailscale-serve-mac: {error}", file=sys.stderr)
        return 2 if isinstance(error, WrongArgumentError) else 1
    if text:
        print(text)
    return 0
