"""One change to the Serve configuration at a time: read it, refuse or change it, read it back.

The words, rules and refusals are those of the TailscaleServe PowerShell module. Only `tailscale serve` is ever run,
never `tailscale funnel`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

if sys.platform != "win32":
    import fcntl

PATH: Final[re.Pattern[str]] = re.compile(r"/(?:[A-Za-z0-9._~-]+/)*[A-Za-z0-9._~-]*")
TARGET: Final[re.Pattern[str]] = re.compile(r"https?://\S+")
KINDS: Final[tuple[Literal["Proxy", "Path", "Text", "Redirect"], ...]] = ("Proxy", "Path", "Text", "Redirect")
# A job started by launchd has neither Homebrew nor the app on its PATH.
OTHER_PLACES: Final[tuple[str, ...]] = (
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
)
WAIT_SECONDS: Final[int] = 60


class TailscaleServeError(Exception):
    """The change was refused, or could not be made or confirmed. The message says which."""


class WrongArgumentError(TailscaleServeError):
    """A path, target or port that can never work. Nothing was run."""


@dataclass(frozen=True)
class ServePath:
    """One mapping. `kind` is Proxy, Path, Text, Redirect or Other."""

    host_port: str
    https_port: int
    mount: str
    kind: str
    target: str | None
    # http only for a port that was set up with `tailscale serve --http`.
    scheme: Literal["https", "http"] = "https"

    @property
    def url(self) -> str:
        usual: str = ":443" if self.scheme == "https" else ":80"
        return f"{self.scheme}://{self.host_port.removesuffix(usual)}{self.mount}"


@dataclass(frozen=True)
class AddResult:
    path: str
    https_port: int
    target: str
    changed: bool
    action: Literal["Added", "Updated", "Unchanged"]
    # None only for a trial run of a path that does not exist yet.
    url: str | None


@dataclass(frozen=True)
class RemoveResult:
    path: str
    https_port: int
    changed: bool
    action: Literal["Removed", "Absent"]


@dataclass(frozen=True)
class Tailscale:
    """The tailscale program to run, and the socket of the daemon to talk to when it is not the usual one."""

    executable: str | None = None
    socket: str | None = None
    timeout_seconds: float = WAIT_SECONDS

    def _command(self) -> list[str]:
        program: str | None = self.executable or shutil.which("tailscale")
        if program is None:
            program = next((place for place in OTHER_PLACES if Path(place).exists()), None)
        if program is None:
            raise TailscaleServeError(
                "The tailscale CLI was not found on PATH or in its usual places. Pass its full path."
            )
        return [program] if self.socket is None else [program, f"--socket={self.socket}"]

    def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """Run the CLI. The exit code is the caller's to read."""
        try:
            # A process group of its own, because `tailscale` can be a script that starts the real program.
            with subprocess.Popen(
                [*self._command(), *arguments],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            ) as process:
                try:
                    output, problems = process.communicate(timeout=self.timeout_seconds)
                except BaseException:
                    # macOS answers with a PermissionError when everything in the group has ended.
                    with suppress(ProcessLookupError, PermissionError):
                        os.killpg(process.pid, signal.SIGKILL)
                    raise
            return subprocess.CompletedProcess(process.args, process.returncode, output, problems)
        except subprocess.TimeoutExpired as error:
            said: str = error.stdout.decode("utf-8", "replace") if isinstance(error.stdout, bytes) else ""
            raise TailscaleServeError(
                f"tailscale {' '.join(arguments)} did not finish in {self.timeout_seconds:g} seconds. {_one_line(said)}".strip()
            ) from error
        except OSError as error:
            raise TailscaleServeError(f"tailscale could not be started: {error}") from error

    def config(self) -> Mapping[str, object]:
        """What `tailscale serve status --json` says. Raises when it fails or is not JSON, so nobody acts on a guess."""
        done: subprocess.CompletedProcess[str] = self.run("serve", "status", "--json")
        if done.returncode != 0:
            raise TailscaleServeError(
                f"Could not read the Tailscale Serve configuration (exit code {done.returncode}). "
                f"{_one_line(done.stderr)}".rstrip()
            )
        try:
            config: object = json.loads(done.stdout.strip() or "{}")
        except json.JSONDecodeError as error:
            raise TailscaleServeError("The Tailscale Serve status was not valid JSON.") from error
        if config is None:
            return {}
        if not isinstance(config, dict):
            raise TailscaleServeError("The Tailscale Serve status was not a JSON object.")
        return config

    def host_name(self) -> str:
        """This machine's name in its tailnet. Paths that were set under an earlier name stay in the configuration."""
        done: subprocess.CompletedProcess[str] = self.run("status", "--json", "--peers=false")
        try:
            status: object = json.loads(done.stdout) if done.returncode == 0 else None
        except json.JSONDecodeError:
            status = None
        name: object = _child(status, "Self").get("DNSName")
        if not isinstance(name, str) or not name:
            raise TailscaleServeError(
                "Tailscale did not say what this machine is called in its tailnet. Nothing was changed. "
                f"{_one_line(done.stderr)}".rstrip()
            )
        return name.rstrip(".")

    def change(self, *arguments: str) -> str:
        """Run a command that changes something, and return what it said."""
        done: subprocess.CompletedProcess[str] = self.run(*arguments)
        said: str = _one_line(f"{done.stderr}\n{done.stdout}")
        if done.returncode != 0:
            raise TailscaleServeError(
                f"tailscale {' '.join(arguments)} failed with exit code {done.returncode}. {said}".rstrip()
            )
        return said


def _one_line(text: str) -> str:
    return " ".join(text.split())[:500]


def _child(parent: object, key: str) -> Mapping[str, object]:
    """The object at `key`, or an empty one when it is missing or null, as Tailscale leaves out what is empty."""
    value: object = parent.get(key) if isinstance(parent, dict) else None
    return value if isinstance(value, dict) else {}


def _port_of(host_port: str) -> int:
    port: str = host_port.rpartition(":")[2]
    return int(port) if port.isdigit() else 0


def _same_mount(left: str, right: str) -> bool:
    return left.rstrip("/") == right.rstrip("/")


def _same_target(left: str | None, right: str) -> bool:
    return left is not None and _comparable(left) == _comparable(right)


def _comparable(target: str) -> str:
    """Without a slash at the end, and with small letters in the scheme and host, where capitals mean nothing."""
    origin: re.Match[str] | None = re.match(r"[^/]*//[^/?#]*", target)
    start: str = origin.group() if origin else ""
    return start.lower() + target[len(start) :].rstrip("/")


def _check_port(https_port: int) -> None:
    if not 1 <= https_port <= 65535:
        raise WrongArgumentError(f"{https_port} is not a port")


def _check_path(path: str) -> None:
    if PATH.fullmatch(path) is None:
        raise WrongArgumentError(f"{path!r} is not a path like /, /name or /a/b of letters, digits and ._~-")


def _with_foreground(config: Mapping[str, object]) -> Iterator[Mapping[str, object]]:
    """The configuration, and one more for each `tailscale serve` or `funnel` that runs in a terminal right now."""
    yield config
    for session in _child(config, "Foreground").values():
        if isinstance(session, dict):
            yield session


def assert_no_funnel(config: Mapping[str, object], https_port: int = 443) -> None:
    """Raise when Funnel is enabled on an HTTPS port, because Serve paths there would be public."""
    host_port: str | None = _funnel_port(config, https_port)
    if host_port is not None:
        raise TailscaleServeError(
            f"Funnel is enabled on HTTPS port {https_port} ({host_port}). "
            "Serve paths there would be public, so nothing was changed."
        )


def _paths(
    config: Mapping[str, object], path: str | None = None, https_port: int | None = None, host: str | None = None
) -> list[ServePath]:
    found: list[ServePath] = []
    for host_port, web in _child(config, "Web").items():
        port: int = _port_of(host_port)
        if https_port not in (None, port) or host not in (None, host_port.rpartition(":")[0]):
            continue
        is_http: bool = _child(_child(config, "TCP"), str(port)).get("HTTP") is True
        for mount, handler in _child(web, "Handlers").items():
            if path is not None and not _same_mount(mount, path):
                continue
            fields: Mapping[str, object] = handler if isinstance(handler, dict) else {}
            kind: str = next((each for each in KINDS if fields.get(each)), "Other")
            target: str | None = None if kind == "Other" else str(fields[kind])
            found.append(ServePath(host_port, port, mount, kind, target, "http" if is_http else "https"))
    return found


def get_serve_paths(
    path: str | None = None, *, https_port: int | None = None, tailscale: Tailscale | None = None
) -> tuple[ServePath, ...]:
    """The path mappings of this machine. `path` matches with or without a slash at its end."""
    return tuple(_paths((tailscale or Tailscale()).config(), path, https_port))


@contextmanager
def _only_change() -> Iterator[None]:
    """One change at a time for this user, so two runs do not take each other's change for a disturbance."""
    if sys.platform == "win32":
        raise TailscaleServeError("This runs on macOS and Linux only. On Windows, use the TailscaleServe PowerShell module.")
    try:
        lock: Path = Path.home() / ".local/state/tailscale-serve-mac.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        opened: TextIO = lock.open("a", encoding="utf-8")
    except (OSError, RuntimeError) as error:
        raise TailscaleServeError(f"The lock could not be made: {error}. Nothing was changed.") from error
    deadline: float = time.monotonic() + WAIT_SECONDS
    with opened as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TailscaleServeError(
                        f"Another change to Tailscale Serve has held {lock} for {WAIT_SECONDS} seconds. "
                        "Nothing was changed."
                    ) from None
                time.sleep(0.1)
        # Closing the file lets go of the lock.
        yield


def _only_match(config: Mapping[str, object], path: str, https_port: int, host: str) -> ServePath | None:
    found: list[ServePath] = _paths(config, path, https_port, host)
    if len(found) > 1:
        raise TailscaleServeError(f"More than one Serve mapping matches '{path}' on port {https_port}.")
    return found[0] if found else None


def _read_back(cli: Tailscale, changed: str) -> Mapping[str, object]:
    """The configuration after a change. When it cannot be read, the message says that the change was made."""
    try:
        return cli.config()
    except TailscaleServeError as error:
        raise TailscaleServeError(f"{changed}, but the result could not be confirmed. {error}") from error


def _funnel_port(config: Mapping[str, object], https_port: int) -> str | None:
    for part in _with_foreground(config):
        for host_port, enabled in _child(part, "AllowFunnel").items():
            if enabled is True and _port_of(host_port) == https_port:
                return host_port
    return None


def _assert_others_unchanged(
    before: Mapping[str, object], after: Mapping[str, object], mount: str, https_port: int
) -> None:
    def others(config: Mapping[str, object]) -> set[ServePath]:
        return {each for each in _paths(config, https_port=https_port) if not _same_mount(each.mount, mount)}

    if others(before) != others(after):
        raise TailscaleServeError(
            f"Another Serve mapping on port {https_port} changed while '{mount}' was being updated. "
            "Look at the list of paths before going on."
        )


def _assert_root(config: Mapping[str, object], required: str, https_port: int, host: str) -> None:
    roots: list[ServePath] = _paths(config, "/", https_port, host)
    observed: str | None = roots[0].target if len(roots) == 1 and roots[0].kind == "Proxy" else None
    if not _same_target(observed, required):
        raise TailscaleServeError(
            f"Expected the root mapping '/ -> {required}' on port {https_port}, "
            f"observed '/ -> {observed or '<absent>'}'. Serve was left unchanged."
        )


def add_serve_path(
    path: str,
    target: str,
    *,
    https_port: int = 443,
    require_root: str | None = None,
    force: bool = False,
    what_if: bool = False,
    tailscale: Tailscale | None = None,
) -> AddResult:
    """Map a path on this machine's tailnet HTTPS address to an http:// or https:// target.

    A path that already proxies to the target is left alone and nothing is run. One that points somewhere else is
    refused unless `force` is given. `require_root` refuses unless the root path proxies to that target. Afterwards the
    configuration is read back, to confirm the mapping, that Funnel is still off, and that no other mapping on the
    port changed.
    """
    _check_path(path)
    _check_port(https_port)
    if TARGET.fullmatch(target) is None:
        raise WrongArgumentError(f"{target!r} is not an http:// or https:// target")
    cli: Tailscale = tailscale or Tailscale()
    with _only_change():
        before: Mapping[str, object] = cli.config()
        assert_no_funnel(before, https_port)
        host: str = cli.host_name()
        if require_root is not None:
            _assert_root(before, require_root, https_port, host)
        existing: ServePath | None = _only_match(before, path, https_port, host)
        if existing is not None and existing.scheme == "http":
            raise TailscaleServeError(f"Port {https_port} serves HTTP, not HTTPS. It was left unchanged.")
        if existing is not None and existing.kind == "Proxy" and _same_target(existing.target, target):
            return AddResult(existing.mount, https_port, existing.target or target, False, "Unchanged", existing.url)
        if existing is not None and not force:
            raise TailscaleServeError(
                f"The Serve path '{existing.mount}' on port {https_port} already maps to {_describe(existing)}. "
                "Use --force to replace it. It was left unchanged."
            )
        mount: str = path if existing is None else existing.mount
        action: Literal["Added", "Updated"] = "Added" if existing is None else "Updated"
        if what_if:
            return AddResult(mount, https_port, target, False, action, None if existing is None else existing.url)
        said: str = cli.change("serve", "--bg", "--yes", f"--https={https_port}", f"--set-path={mount}", target)
        after: Mapping[str, object] = _read_back(cli, f"The Serve path '{mount}' was {action.lower()}")
        public: str | None = _funnel_port(after, https_port)
        if public is not None:
            raise TailscaleServeError(
                f"The Serve path '{mount}' was {action.lower()} and is public now, "
                f"because Funnel is enabled on HTTPS port {https_port} ({public})."
            )
        confirmed: ServePath | None = _only_match(after, mount, https_port, host)
        if confirmed is None or confirmed.kind != "Proxy" or not _same_target(confirmed.target, target):
            observed: str = "<absent>" if confirmed is None else _describe(confirmed)
            raise TailscaleServeError(
                f"Tailscale accepted the command, but '{mount} -> {target}' was not confirmed (observed '{observed}'). "
                f"It said: {said or 'nothing'}"
            )
        _assert_others_unchanged(before, after, mount, https_port)
        return AddResult(confirmed.mount, https_port, confirmed.target or target, True, action, confirmed.url)


def _describe(existing: ServePath) -> str:
    return existing.kind if existing.target is None else f"{existing.kind} {existing.target}"


def remove_serve_path(
    path: str,
    *,
    target: str | None = None,
    https_port: int = 443,
    allow_root: bool = False,
    what_if: bool = False,
    tailscale: Tailscale | None = None,
) -> RemoveResult:
    """Remove one path mapping and nothing else.

    An absent path is fine and nothing is run. With `target` a path that proxies somewhere else is refused, so a
    program's clean-up only takes away its own. The root path is refused unless `allow_root` is given.
    """
    _check_path(path)
    _check_port(https_port)
    if path == "/" and not allow_root:
        raise TailscaleServeError("Refusing to remove the root path. Pass --allow-root if it should stop serving.")
    cli: Tailscale = tailscale or Tailscale()
    with _only_change():
        before: Mapping[str, object] = cli.config()
        assert_no_funnel(before, https_port)
        host: str = cli.host_name()
        existing: ServePath | None = _only_match(before, path, https_port, host)
        if existing is None:
            return RemoveResult(path, https_port, False, "Absent")
        if target is not None and not (existing.kind == "Proxy" and _same_target(existing.target, target)):
            raise TailscaleServeError(
                f"The Serve path '{existing.mount}' on port {https_port} maps to {_describe(existing)}, "
                f"not to {target}. It was left unchanged."
            )
        if what_if:
            return RemoveResult(existing.mount, https_port, False, "Removed")
        # Without --set-path, `off` would remove every path on the port.
        cli.change("serve", f"--https={https_port}", f"--set-path={existing.mount}", "off")
        after: Mapping[str, object] = _read_back(cli, f"The Serve path '{existing.mount}' was removed")
        left: ServePath | None = _only_match(after, existing.mount, https_port, host)
        if left is not None:
            raise TailscaleServeError(
                f"The Serve path '{existing.mount}' is still present after removal (target '{left.target}')."
            )
        _assert_others_unchanged(before, after, existing.mount, https_port)
        return RemoveResult(existing.mount, https_port, True, "Removed")


def free_https_port(candidates: Sequence[int], *, tailscale: Tailscale | None = None) -> int:
    """The first of these ports that Serve does not use for anything, whether HTTPS, TCP or Funnel."""
    if not candidates:
        raise WrongArgumentError("There are no ports to choose from. The first one comes first.")
    config: Mapping[str, object] = (tailscale or Tailscale()).config()
    used: set[int] = set()
    for part in _with_foreground(config):
        used.update(_port_of(port) for port in _child(part, "TCP"))
        used.update(_port_of(host_port) for host_port in (*_child(part, "Web"), *_child(part, "AllowFunnel")))
    for port in candidates:
        _check_port(port)
        if port not in used:
            return port
    raise TailscaleServeError("Every one of these ports is used by Tailscale Serve already.")
