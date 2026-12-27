"""The `android-device` command."""

from __future__ import annotations

import argparse
import getpass
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final

from uppercut_android_device import session
from uppercut_android_device.adb import Adb, find_adb
from uppercut_android_device.errors import PhoneError, PhoneNotFound, PhoneUnavailable
from uppercut_android_device.logs import LogLine
from uppercut_android_device.phone import Before, Phone, Started, connect
from uppercut_android_device.screen import Node, Target
from uppercut_android_device.session import Session

DONE: Final[int] = 0
FAILED: Final[int] = 1
WRONG_USE: Final[int] = 2
UNAVAILABLE: Final[int] = 3


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(arguments: Sequence[str] | None = None) -> int:
    options: argparse.Namespace = _parser().parse_args(arguments)
    run: Callable[[argparse.Namespace], int] = options.run
    show_any_name()
    try:
        return run(options)
    except PhoneUnavailable as error:
        print(f"android-device: {error}", file=sys.stderr)
        return UNAVAILABLE
    except PhoneError as error:
        print(f"android-device: {error}", file=sys.stderr)
        return FAILED
    except OSError as error:
        print(f"android-device: {error}", file=sys.stderr)
        return FAILED
    except ValueError as error:
        print(f"android-device: {error}", file=sys.stderr)
        return WRONG_USE


# Commands that need no borrowed phone


def _devices(options: argparse.Namespace) -> int:
    for device in Adb(options.adb or find_adb()).devices():
        print(f"{device.serial}  {device.state}  {device.model}".rstrip())
    return DONE


def _borrow(options: argparse.Namespace) -> int:
    note: Path = options.session
    since: str = session.reserve(note, options.by)
    try:
        phone: Phone = connect(
            options.package, serial=options.serial, model=options.model, adb=options.adb
        )
        before: Before = phone.begin(
            wait_seconds=options.wait,
            allow_locked=options.allow_locked,
            tell=lambda reason: print(f"waiting: {reason}", file=sys.stderr, flush=True),
        )
        session.save(
            note,
            Session(
                serial=phone.serial,
                number=phone.number(),
                package=phone.package,
                by=options.by,
                since=since,
                was_awake=before.was_awake,
                was_running=before.was_running,
            ),
        )
    except BaseException:
        # Also when Ctrl-C ends the wait: a phone that was never borrowed must not look taken.
        session.release(note)
        raise
    print(f"borrowed {phone.serial} for {phone.package}")
    return DONE


# Commands on the borrowed phone


def _borrowed(options: argparse.Namespace) -> Phone:
    held: Session = session.load(options.session)
    phone: Phone = Phone(Adb(options.adb or find_adb()), held.serial, held.package)
    number: str = phone.number()
    if number != held.number:
        raise PhoneNotFound(
            f"the phone at {held.serial} is now {number or 'unknown'}, and {held.number} was"
            " borrowed. Nothing was done"
        )
    return phone


def _give_back(options: argparse.Namespace) -> int:
    if options.forget:
        session.forget(options.session)
        print("the note is cleared, and the phone was not touched")
        return DONE
    held: Session = session.load(options.session)
    before: Before = Before(was_awake=held.was_awake, was_running=held.was_running)
    print(_borrowed(options).give_back(before, keep_app=options.keep_app))
    session.release(options.session)
    return DONE


def _state(options: argparse.Namespace) -> int:
    print(json.dumps(asdict(_borrowed(options).state())))
    return DONE


def _install(options: argparse.Namespace) -> int:
    _borrowed(options).install(options.apk)
    print(f"installed {options.apk.name}")
    return DONE


def _launch(options: argparse.Namespace) -> int:
    started: Started = _borrowed(options).launch(
        options.activity, link=options.link, is_fresh=not options.keep_running
    )
    took: str = "" if started.total_ms is None else f" in {started.total_ms} ms"
    print(f"started{took}; for its log: --since '{started.since}'")
    return DONE


def _stop(options: argparse.Namespace) -> int:
    _borrowed(options).stop()
    return DONE


def _tap(options: argparse.Namespace) -> int:
    phone: Phone = _borrowed(options)
    if options.at is not None:
        phone.tap_at(options.at[0], options.at[1])
        return DONE
    node: Node = phone.tap(
        _target(options),
        wait_seconds=options.wait,
        index=options.index,
        is_prompt=options.permission_prompt,
    )
    print(f"pressed {node.label or node.resource_id} at {node.box.centre}")
    return DONE


def _swipe(options: argparse.Namespace) -> int:
    phone: Phone = _borrowed(options)
    phone.swipe((options.x1, options.y1), (options.x2, options.y2), options.milliseconds)
    return DONE


def _press(options: argparse.Namespace) -> int:
    _borrowed(options).press(options.key)
    return DONE


def _type(options: argparse.Namespace) -> int:
    _borrowed(options).type_text(options.text)
    return DONE


def _scroll_to(options: argparse.Namespace) -> int:
    direction: str = "up" if options.up else "down"
    _print_node(_borrowed(options).scroll_to(_target(options), direction=direction))
    return DONE


def _wait_for(options: argparse.Namespace) -> int:
    _print_node(
        _borrowed(options).wait_for(
            _target(options),
            wait_seconds=options.wait,
            index=options.index,
            is_prompt=options.permission_prompt,
        )
    )
    return DONE


def _screen(options: argparse.Namespace) -> int:
    phone: Phone = _borrowed(options)
    shown: list[Node] = [
        node for node in phone.screen().nodes if node.package == phone.package and node.label
    ]
    for node in shown:
        _print_node(node)
    return DONE if shown else FAILED


def _screenshot(options: argparse.Namespace) -> int:
    _borrowed(options).screenshot(options.file, crop=options.crop)
    print(options.file)
    return DONE


def _logs(options: argparse.Namespace) -> int:
    for line in _borrowed(options).logs(options.since):
        print(line)
    return DONE


def _crashes(options: argparse.Namespace) -> int:
    found: tuple[LogLine, ...] = _borrowed(options).crashes(options.since)
    for line in found:
        print(line)
    return FAILED if found else DONE


def _print_node(node: Node) -> None:
    x: int
    y: int
    x, y = node.box.centre
    off: str = "" if node.is_enabled else "  (off)"
    name: str = f"  [{node.resource_id}]" if node.resource_id else ""
    print(f"{x:5} {y:5}  {node.label}{name}{off}")


def _target(options: argparse.Namespace) -> Target:
    return Target(text=options.text, part=options.part, resource_id=options.id)


def _user() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError, ImportError):
        return "somebody"


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="android-device",
        description="Installs an app on one Android phone and drives it there, over adb.",
        epilog="Exit status: 0 done, 1 the step failed, 2 wrong use, 3 the phone cannot be"
        " used now: not connected, locked or in use.",
    )
    parser.add_argument("--adb", type=Path, help="the adb program (default: found on the PATH)")
    parser.add_argument(
        "--session",
        type=Path,
        default=session.default_file(),
        metavar="FILE",
        help="where the borrowed phone is noted; one file for each phone used at the same time",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(
        dest="command", required=True
    )

    def command(
        name: str, run: Callable[[argparse.Namespace], int], help_text: str
    ) -> argparse.ArgumentParser:
        added: argparse.ArgumentParser = commands.add_parser(name, help=help_text)
        added.set_defaults(run=run)
        return added

    command("devices", _devices, "list what adb is connected to")

    borrow: argparse.ArgumentParser = command("borrow", _borrow, "take the phone for one app")
    borrow.add_argument("--package", required=True, help="the only app that may be touched")
    borrow.add_argument(
        "--serial",
        default=os.environ.get("ANDROID_SERIAL") or None,
        help="its serial number or HOST:PORT (default $ANDROID_SERIAL, or the only phone there)",
    )
    borrow.add_argument("--model", help="refuse a phone that is not this model")
    borrow.add_argument("--by", default=_user(), metavar="WHO", help="who borrows it, for others")
    borrow.add_argument(
        "--wait", type=float, default=0.0, metavar="SECONDS", help="wait while it is in use"
    )
    borrow.add_argument(
        "--allow-locked", action="store_true", help="for work without the screen, such as install"
    )

    give_back: argparse.ArgumentParser = command("give-back", _give_back, "leave it as it was")
    give_back.add_argument(
        "--keep-app", action="store_true", help="do not stop the app, so it still gets messages"
    )
    give_back.add_argument(
        "--forget", action="store_true", help="only clear the note, for a phone that is gone"
    )

    command("state", _state, "print whether it is awake and locked, and what is in front")
    command("install", _install, "install or update the app and keep its data").add_argument(
        "apk", type=Path
    )
    launch: argparse.ArgumentParser = command("launch", _launch, "start the app")
    launch.add_argument("activity", nargs="?", help="default: what its icon opens")
    launch.add_argument("--link", help="open this address in the app")
    launch.add_argument("--keep-running", action="store_true", help="do not stop it first")
    command("stop", _stop, "stop the app")

    tap: argparse.ArgumentParser = command("tap", _tap, "press what has this text")
    _add_target(tap)
    _add_waiting(tap)
    tap.add_argument("--at", type=int, nargs=2, metavar=("X", "Y"), help="press a point instead")
    wait_for: argparse.ArgumentParser = command("wait-for", _wait_for, "wait until it is there")
    _add_target(wait_for)
    _add_waiting(wait_for)
    scroll: argparse.ArgumentParser = command("scroll-to", _scroll_to, "scroll until it is there")
    _add_target(scroll)
    scroll.add_argument("--up", action="store_true")
    swipe: argparse.ArgumentParser = command("swipe", _swipe, "move a finger")
    for name in ("x1", "y1", "x2", "y2"):
        swipe.add_argument(name, type=int)
    swipe.add_argument("milliseconds", type=int, nargs="?", default=300)
    command("press", _press, "press a key, such as BACK").add_argument("key")
    command("type", _type, "type into the field with the cursor").add_argument("text")

    command("screen", _screen, "list the texts of the app and where they are")
    screenshot: argparse.ArgumentParser = command("screenshot", _screenshot, "save a picture")
    screenshot.add_argument("file", type=Path)
    screenshot.add_argument(
        "--crop", type=int, default=0, metavar="ROWS", help="leave out the status bar on top"
    )
    for name, run, help_text in (
        ("logs", _logs, "print what the app logged"),
        ("crashes", _crashes, "print where it crashed, and exit with 1 if it did"),
    ):
        command(name, run, help_text).add_argument("--since", metavar="TIME")
    return parser


def _add_target(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("text", nargs="?", help="the whole text or description, in any case")
    parser.add_argument("--part", help="a piece of the text")
    parser.add_argument("--id", help="its resource id")


def _add_waiting(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--wait", type=float, default=8.0, metavar="SECONDS")
    parser.add_argument("--index", type=int, help="which one, from 0, when there are several")
    parser.add_argument(
        "--permission-prompt", action="store_true", help="look in Android's permission question"
    )
