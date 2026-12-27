"""Answers the parts of the tailscale CLI that this package runs, with a Serve configuration kept in a file.

What it prints, its exit codes and what it does to the configuration were taken from tailscale 1.106.8: its source for
`serve`, and the recorded answers of the real program.

STAND_IN_STATE is the file. STAND_IN_FAULT makes it go wrong in one way.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import sys
import time
from pathlib import Path
from typing import Final, NoReturn, TypedDict
from urllib.parse import urlsplit

HOST: Final[str] = "machine.tailnet.example"
STATE: Final[Path] = Path(os.environ["STAND_IN_STATE"])
FAULT: Final[str] = os.environ.get("STAND_IN_FAULT", "")


class Web(TypedDict):
    Handlers: dict[str, dict[str, str]]


class Config(TypedDict, total=False):
    TCP: dict[str, dict[str, object]]
    Web: dict[str, Web]
    AllowFunnel: dict[str, bool]
    Foreground: dict[str, Config]


def refuse(problem: str) -> NoReturn:
    print(f"error: {problem}\n\ntry `tailscale serve --help` for usage info", file=sys.stderr)
    raise SystemExit(1)


def clean_mount(mount: str) -> str:
    path: str = mount if mount.startswith("/") else f"/{mount}"
    if posixpath.normpath(path) not in (path, path.rstrip("/") or "/"):
        print(f'failed to clean the mount point: invalid mount point "{path}"', file=sys.stderr)
        raise SystemExit(1)
    return path


def save(config: Config) -> None:
    """Tailscale leaves out a map that has nothing in it."""
    STATE.write_text(json.dumps({key: value for key, value in config.items() if value}), encoding="utf-8")


def set_path(config: Config, port: str, mount: str, target: str) -> None:
    if "TCPForward" in config.get("TCP", {}).get(port, {}):
        refuse("failed apply web serve: cannot serve web; already serving TCP")
    if urlsplit(target).hostname in ("127.0.0.1", "localhost") and urlsplit(target).port is None:
        refuse(f'failed apply web serve: port required for localhost target "{target}"')
    if any(port in session.get("TCP", {}) for session in config.get("Foreground", {}).values()):
        said: str = f"sending serve config: updating config: foreground listener already exists for port {port}"
        print(said, file=sys.stderr)
        raise SystemExit(1)
    if config.get("TCP", {}).get(port, {}).get("HTTP"):
        said = (
            f'sending serve config: updating config: want to serve "https", but port {port} is already serving "http"'
        )
        print(said, file=sys.stderr)
        raise SystemExit(1)
    config.setdefault("TCP", {})[port] = {"HTTPS": True}
    handlers: dict[str, dict[str, str]] = config.setdefault("Web", {}).setdefault(f"{HOST}:{port}", {"Handlers": {}})[
        "Handlers"
    ]
    for other in [each for each in handlers if each.rstrip("/") == mount.rstrip("/")]:
        del handlers[other]
    handlers[mount] = {"Proxy": target}
    if FAULT == "disturbs another path":
        handlers["/other"] = {"Proxy": "http://127.0.0.1:1"}
    if FAULT == "turns Funnel on":
        config["AllowFunnel"] = {f"{HOST}:{port}": True}
    save(config)
    print(f"Available within your tailnet:\n\nhttps://{HOST}{'' if port == '443' else ':' + port}{mount}")
    print(f"|-- proxy {target}\n\nServe started and running in the background.")
    print(f"To disable the proxy, run: tailscale serve --https={port} off")


def turn_off(config: Config, port: str, mount: str | None) -> None:
    if "TCPForward" in config.get("TCP", {}).get(port, {}):
        refuse("failed to remove web serve: cannot remove web handler; currently serving TCP")
    host_port: str = f"{HOST}:{port}"
    handlers: dict[str, dict[str, str]] = config.get("Web", {}).get(host_port, {"Handlers": {}})["Handlers"]
    going: list[str] = list(handlers) if mount is None else [mount]
    if not handlers or any(each not in handlers for each in going):
        refuse("failed to remove web serve: handler does not exist")
    for each in going:
        del handlers[each]
    if not handlers:
        del config["Web"][host_port]
        config["TCP"].pop(port, None)
        config.get("AllowFunnel", {}).pop(host_port, None)
    save(config)


def main() -> None:
    arguments: list[str] = [each for each in sys.argv[1:] if not each.startswith("--socket=")]
    if arguments == ["status", "--json", "--peers=false"]:
        name: str = "" if FAULT == "logged out" else f"{HOST}."
        print(json.dumps({"BackendState": "Running", "Self": {"DNSName": name}}))
        return
    if arguments[:1] != ["serve"]:
        print(f"this stand-in only knows `serve` and `status --json`, not {arguments}", file=sys.stderr)
        raise SystemExit(2)
    if arguments == ["serve", "set-raw"]:
        STATE.write_text(sys.stdin.read(), encoding="utf-8")
        return
    config: Config = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    print("Warning: client version is not the same as tailscaled server version", file=sys.stderr)
    if arguments == ["serve", "status", "--json"]:
        if FAULT == "status fails" or (FAULT == "status fails after the change" and "/env" in json.dumps(config)):
            print("failed to connect to local Tailscale service; is Tailscale running?", file=sys.stderr)
            raise SystemExit(1)
        print("not JSON" if FAULT == "status is not JSON" else json.dumps(config, indent=2))
        return
    if FAULT == "waits for ever":
        print("\nServe is not enabled on your tailnet.\nTo enable, visit:\n", flush=True)
        time.sleep(60)
    if FAULT == "does nothing":
        # What the CLI does when HTTPS is off for the tailnet and it is told not to wait: a text, and exit code 0.
        print("\nServe is not enabled on your tailnet.\nTo enable, visit:\n")
        return
    flags: dict[str, str] = dict(each[2:].split("=", 1) for each in arguments if re.match(r"--[a-z-]+=", each))
    mount: str | None = clean_mount(flags["set-path"]) if "set-path" in flags else None
    if arguments[-1] == "off":
        turn_off(config, flags["https"], mount)
    elif "--bg" in arguments:
        set_path(config, flags["https"], mount or "/", arguments[-1])
    else:
        print("without --bg the real program stays in the foreground", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
