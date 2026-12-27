"""The simulator-pool command."""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .choose import LATEST, SETTLE_SECONDS, Model
from .command import Signals, Stopped, run
from .pool import BusyError, Lease, Request, clean_up, ensure, lease
from .records import Note, Slot, all_slots, state_folder
from .settings import Settings
from .simctl import SimulatorError

SECONDS_IN: Final[dict[str, int]] = {"": 1, "s": 1, "m": 60, "h": 3600}
TEXT_SIZES: Final[tuple[str, ...]] = (
    *("extra-small", "small", "medium", "large", "extra-large", "extra-extra-large", "extra-extra-extra-large"),
    *("accessibility-medium", "accessibility-large", "accessibility-extra-large", "accessibility-extra-extra-large"),
    "accessibility-extra-extra-extra-large",
)
EPILOG: Final[str] = """\
The command gets the simulator's id in $SIMULATOR_UDID, its name in $SIMULATOR_NAME and a paired phone's id in
$SIMULATOR_PHONE_UDID. {udid}, {name} and {phone} in its arguments are replaced too.

Exit code: the command's own from `run`. 2: wrong use. 69: this Mac cannot give that simulator. 75: --wait passed.
128 and the signal's number when it was stopped.
"""


@dataclass
class Options(argparse.Namespace):
    """The command line, parsed."""

    action: str = ""
    name: str = ""
    device: str = ""
    runtime: str = LATEST
    phone: Model | None = None
    slots: int = 1
    settle: float = SETTLE_SECONDS
    wait: float | None = None
    owner: str = ""
    throwaway: bool = False
    keep_booted: bool = False
    erase: bool = False
    time: str | None = None
    appearance: str | None = None
    text_size: str | None = None
    contrast: str | None = None
    install: list[Path] = field(default_factory=list)
    grant: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    command: list[str] = field(default_factory=list)


def _duration(text: str) -> float:
    match: re.Match[str] | None = re.fullmatch(r"(\d+)([smh]?)", text)
    if match is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time such as 90s, 30m or 2h")
    return int(match.group(1)) * SECONDS_IN[match.group(2)]


def _count(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not 1 or more")
    return int(text)


def _phone(text: str) -> Model:
    name, _, device = text.partition("=")
    if not name or not device:
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=MODEL")
    return Model(name, device)


def _grant(text: str) -> tuple[str, tuple[str, ...]]:
    bundle, _, services = text.partition("=")
    if not bundle or not services or not all(services.split(",")):
        raise argparse.ArgumentTypeError(f"{text!r} is not BUNDLE=SERVICE,SERVICE")
    return bundle, tuple(services.split(","))


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    shared: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--name", required=True, help='the simulator\'s name, such as "Shop iPhone"; jobs that say the same name take turns')
    shared.add_argument("--device", required=True, metavar="MODEL", help='"iPhone 17", iPhone-17, or a family (iPhone, iPad, Apple TV, Apple Watch)')
    shared.add_argument("--runtime", default=LATEST, metavar="VERSION", help="26 or 26.4 (default: the newest installed one)")
    shared.add_argument("--phone", type=_phone, metavar="NAME=MODEL", help="the iPhone to pair a watch with; both are yours")
    shared.add_argument("--slots", type=_count, default=1, metavar="N", help="how many of these there may be: NAME, NAME 2, ... NAME N")
    shared.add_argument("--settle", type=_duration, default=SETTLE_SECONDS, metavar="TIME", help="how long to look before making one (default 60s)")

    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="simulator-pool", description="Lend each job on a Mac a simulator of its own, and put it back afterwards.", epilog=EPILOG
    )
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    actions: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    job: argparse.ArgumentParser = actions.add_parser("run", parents=[shared], help="run a command with a simulator of its own", epilog=EPILOG)
    job.formatter_class = argparse.RawDescriptionHelpFormatter
    job.add_argument("--wait", type=_duration, metavar="TIME", help="give up after 90s, 30m or 2h (default: wait as long as it takes)")
    job.add_argument("--owner", default="", help="who you are, for the others that wait")
    job.add_argument("--throwaway", action="store_true", help="make a new one and delete it afterwards")
    job.add_argument("--keep-booted", action="store_true", help="leave it on, so the next job starts sooner")
    job.add_argument("--erase", action="store_true", help="empty it first")
    job.add_argument("--time", metavar="9:41", help="the clock in the status bar, with a full battery and full signal")
    job.add_argument("--appearance", choices=["dark", "light"])
    job.add_argument("--text-size", choices=TEXT_SIZES, metavar="SIZE", help="large is the normal size; accessibility-extra-extra-extra-large the biggest")
    job.add_argument("--contrast", choices=["high", "normal"])
    job.add_argument("--install", type=Path, action="append", metavar="APP", help="install a built .app")
    job.add_argument("--grant", type=_grant, action="append", metavar="BUNDLE=SERVICES", help="allow com.example.shop=photos,microphone without asking")
    job.add_argument("command", nargs=argparse.REMAINDER, metavar="-- COMMAND", help="what to run")
    actions.add_parser("ensure", parents=[shared], help="find or make the simulators and print their ids")
    actions.add_parser("list", help="which simulators the pool knows and who has them")
    actions.add_parser("clean", help="put right what jobs that died left behind (every run does this too)")
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Runs one action and gives its exit code back."""
    parser: argparse.ArgumentParser = build_parser()
    options: Options = parser.parse_args(arguments, namespace=Options())
    command: list[str] = options.command[1:] if options.command[:1] == ["--"] else options.command
    if options.action == "run" and not command:
        parser.error("run needs a command after --")
    if options.throwaway and (options.slots > 1 or options.phone is not None or options.keep_booted):
        parser.error("--throwaway does not go with --slots, --phone or --keep-booted")
    signals: Signals = Signals()
    try:
        with signals.watched():
            if options.action == "run":
                return _run(_request(options, command), command, signals)
            if options.action == "ensure":
                for device in ensure(_request(options, command)):
                    print(f"{device.udid} {device.name}")
            elif options.action == "clean":
                clean_up(state_folder())
            else:
                _list()
            return 0
    except BusyError as error:
        return _stop(error, 75)
    except SimulatorError as error:
        return _stop(error, 69)
    except Stopped as stopped:
        return 128 + stopped.number


def _stop(error: Exception, code: int) -> int:
    print(f"simulator-pool: {error}", file=sys.stderr)
    return code


def _request(options: Options, command: list[str]) -> Request:
    return Request(
        model=Model(options.name, options.device, options.runtime),
        phone=options.phone,
        settings=Settings(
            time=options.time,
            appearance=options.appearance,
            text_size=options.text_size,
            contrast=None if options.contrast is None else options.contrast == "high",
            install=tuple(options.install or ()),
            grant=tuple((bundle, service) for bundle, services in options.grant or () for service in services),
            erase=options.erase,
        ),
        slots=options.slots,
        wait=options.wait,
        keep_booted=options.keep_booted,
        throwaway=options.throwaway,
        owner=": ".join(filter(None, [options.owner, shlex.join(command)[:80]])),
        settle=round(options.settle),
    )


def _run(request: Request, command: Sequence[str], signals: Signals) -> int:
    with lease(request) as given:
        try:
            return run([_fill(word, given) for word in command], given.environment(), given.handles)
        finally:
            signals.ignore()


def _fill(word: str, given: Lease) -> str:
    return word.replace("{udid}", given.udid).replace("{name}", given.name).replace("{phone}", given.phone or "{phone}")


def _list() -> None:
    for slot in sorted(all_slots(state_folder()), key=_name):
        note: Note = slot.read()
        state: str = "in use" if slot.is_held() else "left over" if note.undo else "free"
        holder: str = f"  {note.holder or 'starting'}{f' since {note.since}' if note.since else ''}" if state != "free" else ""
        print(f"{state:9}  {note.udid or '-':36}  {slot.name}{holder}")


def _name(slot: Slot) -> str:
    return slot.name
