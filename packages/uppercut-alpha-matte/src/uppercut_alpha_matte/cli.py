"""The alpha-matte command."""

from __future__ import annotations

import argparse
import io
import math
import sys
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, UnidentifiedImageError
from uppercut_rawvideo_decoder import DecodeError

from .defects import Defect, cutout_defects
from .files import AlphaFacts, AlphaFileError, Output, check_alpha, matte_videos, refuse_to_overwrite
from .pixels import Color, KeyMethod, MatteError, Picture, corner_color, difference_matte, key_matte, recomposite_error


class Arguments(argparse.Namespace):
    """The command line, parsed."""

    command: Literal["video", "image", "key", "check", "defects"]
    passes: list[tuple[Path, Color]]
    out: list[Path]
    size: tuple[int, int] | None
    fps: Fraction | None
    scale_flags: str
    crf: int
    skip: int
    snap: float
    max_error: float | None
    on: list[Path]
    background: list[Color]
    picture: Path
    color: Color | None
    method: KeyMethod | None
    soft: float
    hard: float
    files: list[Path]


def parse_color(text: str) -> Color:
    """#rrggbb, with or without the #."""
    digits: str = text.removeprefix("#")
    try:
        red, green, blue = bytes.fromhex(digits)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a color such as #00ff00") from error
    return red, green, blue


def parse_pass(text: str) -> tuple[Path, Color]:
    """#000000=over-black.avi"""
    color, equals, path = text.partition("=")
    if not equals or not path:
        raise argparse.ArgumentTypeError(f"{text!r} is not a pass such as '#000000=over-black.avi'")
    return Path(path), parse_color(color)


def parse_size(text: str) -> tuple[int, int]:
    """3840x2160"""
    width, cross, height = text.lower().partition("x")
    if not cross or not width.isdigit() or not height.isdigit() or min(int(width), int(height)) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size such as 3840x2160")
    return int(width), int(height)


def parse_rate(text: str) -> Fraction:
    """24 or 24000/1001"""
    try:
        rate: Fraction = Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise argparse.ArgumentTypeError(f"{text!r} is not a frame rate such as 24 or 24000/1001") from error
    if rate <= 0:
        raise argparse.ArgumentTypeError("a frame rate is more than 0")
    return rate


def read_limit(text: str) -> float | None:
    """A number from 0 to 255, or off."""
    if text == "off":
        return None
    try:
        limit: float = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{text!r} is neither a number nor off") from error
    if not 0 <= limit < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a limit from 0 to 255")
    return limit


def parse_picture(text: str) -> Path:
    """A .png, the only kind of picture here that keeps transparency."""
    if Path(text).suffix.lower() != ".png":
        raise argparse.ArgumentTypeError(f"{text!r} does not end in .png")
    return Path(text)


def _parser() -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="alpha-matte",
        description="Get real transparency from renders over flat backgrounds and write files that keep it.",
        epilog="Exit code 0 means done or checked, 1 that it failed, 2 a wrong command.",
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(dest="command", required=True)
    video: argparse.ArgumentParser = commands.add_parser("video", help="the same video rendered over two or more backgrounds")
    video.add_argument("passes", nargs="+", type=parse_pass, metavar="COLOR=FILE", help="such as '#000000=black.avi' '#ffffff=white.avi'")
    video.add_argument(
        "--out",
        action="append",
        required=True,
        type=Path,
        metavar="FILE",
        help=".mov ProRes 4444, .webm VP9, .mkv FFV1, frame%%05d.png, .mp4 preview; may be repeated",
    )
    video.add_argument("--size", type=parse_size, metavar="WxH")
    video.add_argument("--fps", type=parse_rate, metavar="RATE", help="repeat or drop frames for this rate")
    video.add_argument("--scale-flags", default="lanczos", metavar="NAME", help="lanczos, neighbor for pixel art, area (default lanczos)")
    video.add_argument("--crf", type=int, default=18, metavar="N", help="quality of .webm and .mp4 (default 18)")
    video.add_argument("--skip", type=int, default=0, metavar="N", help="leave out this many frames at the start of every pass")
    _add_limits(video)
    image: argparse.ArgumentParser = commands.add_parser("image", help="the same picture over two or more backgrounds")
    image.add_argument("--on", action="append", required=True, type=Path, metavar="FILE", help="a render on a flat background; repeat it")
    image.add_argument(
        "--background", action="append", default=[], type=parse_color, metavar="COLOR", help="of each --on, in order (default: its corners)"
    )
    image.add_argument("--out", action="append", required=True, type=parse_picture, metavar="FILE.png")
    _add_limits(image)
    key: argparse.ArgumentParser = commands.add_parser("key", help="one picture over one key color, when that is all there is")
    key.add_argument("picture", type=Path, metavar="FILE")
    key.add_argument("--out", action="append", required=True, type=parse_picture, metavar="FILE.png")
    key.add_argument("--color", type=parse_color, metavar="COLOR", help="the key (default: the corners)")
    key.add_argument("--method", choices=["hue", "distance"], help="(default hue, or distance for a grey key)")
    key.add_argument("--soft", type=float, default=0.04, metavar="SHARE", help="distance: clear below this (default 0.04)")
    key.add_argument("--hard", type=float, default=0.25, metavar="SHARE", help="distance: opaque above this (default 0.25)")
    key.add_argument("--snap", type=float, default=0.02, metavar="SHARE", help="alpha this near 0 or 1 becomes 0 or 1 (default 0.02)")
    check: argparse.ArgumentParser = commands.add_parser("check", help="decode videos and make sure that they have transparency")
    check.add_argument("files", nargs="+", type=Path, metavar="FILE")
    defects: argparse.ArgumentParser = commands.add_parser("defects", help="places to look at in cut-outs: holes and straight cut sides")
    defects.add_argument("files", nargs="+", type=Path, metavar="FILE.png")
    return parser


def _add_limits(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--snap", type=float, default=0.0, metavar="SHARE", help="alpha this near 0 or 1 becomes 0 or 1; 0.02 suits lossy input (default 0)"
    )
    parser.add_argument(
        "--max-error",
        type=read_limit,
        default=12.0,
        metavar="N",
        help="how far the matte may be off when it is laid back, 0 to 255 or off (default 12)",
    )


def _load(path: Path) -> Picture:
    try:
        with Image.open(path) as image:
            if image.has_transparency_data and np.asarray(image.convert("RGBA"))[..., 3].min() < 255:
                raise MatteError(f"{path} has transparency already")
            return np.asarray(image.convert("RGB"))
    except (OSError, UnidentifiedImageError) as error:
        raise MatteError(f"{path} is not a picture that can be read: {error}") from error


def _save(rgba: Picture, outputs: Sequence[Path]) -> None:
    alpha: Picture = rgba[..., 3]
    if not alpha.any():
        raise MatteError("everything came out transparent, so nothing was written")
    for path in outputs:
        Image.fromarray(rgba).save(path)
    opaque: float = float((alpha == 255).mean())
    clear: float = float((alpha == 0).mean())
    print(f"{', '.join(map(str, outputs))}: {opaque:.1%} opaque, {1 - opaque - clear:.1%} partly, {clear:.1%} clear")


def _video(arguments: Arguments) -> None:
    outputs: list[Output] = [
        Output(path, size=arguments.size, fps=arguments.fps, scale_flags=arguments.scale_flags, crf=arguments.crf) for path in arguments.out
    ]
    count: int = matte_videos(arguments.passes, outputs, skip_frames=arguments.skip, snap=arguments.snap, most_error=arguments.max_error)
    print(f"{count} frames to {', '.join(map(str, arguments.out))}")


def _image(arguments: Arguments) -> None:
    refuse_to_overwrite(arguments.out, arguments.on)
    pictures: list[Picture] = [_load(path) for path in arguments.on]
    backgrounds: list[Color] = arguments.background or [corner_color(picture) for picture in pictures]
    rgba: Picture = difference_matte(pictures, backgrounds, snap=arguments.snap)
    error: float = recomposite_error(rgba, pictures, backgrounds)
    if arguments.max_error is not None and error > arguments.max_error:
        raise MatteError(
            f"the pictures do not fit together (off by {error:.0f} of 255, the limit is {arguments.max_error:g}): "
            "they are not aligned, or a background is not flat"
        )
    _save(rgba, arguments.out)


def _key(arguments: Arguments) -> None:
    refuse_to_overwrite(arguments.out, [arguments.picture])
    picture: Picture = _load(arguments.picture)
    color: Color = arguments.color or corner_color(picture)
    _save(
        key_matte(picture, color, method=arguments.method, soft=arguments.soft, hard=arguments.hard, snap=arguments.snap),
        arguments.out,
    )


def _check(arguments: Arguments) -> None:
    for path in arguments.files:
        facts: AlphaFacts = check_alpha(path)
        edges: str = "with soft edges" if facts.has_soft_edges else "with hard edges only"
        print(f"{path}: {facts.codec} {facts.pixel_format}, {facts.frames} frames, alpha {facts.lowest} to {facts.highest} {edges}")


def _defects(arguments: Arguments) -> None:
    for path in arguments.files:
        try:
            with Image.open(path) as image:
                found: list[Defect] = cutout_defects(np.asarray(image.convert("RGBA")))
        except (OSError, UnidentifiedImageError) as error:
            raise MatteError(f"{path} is not a picture that can be read: {error}") from error
        except MatteError as error:
            raise MatteError(f"{path}: {error}") from error
        for defect in found:
            left, top, right, bottom = defect.box
            what: str = "hole" if defect.side is None else f"cut straight by the {defect.side} edge"
            print(f"{path}: {what}, {right - left}x{bottom - top} at {left},{top}")
        if not found:
            print(f"{path}: no holes, no straight cuts")


def show_any_name() -> None:
    """A text that the terminal cannot show is printed with escapes, and does not end the run halfway."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    arguments: Arguments = _parser().parse_args(argv, namespace=Arguments())
    show_any_name()
    try:
        match arguments.command:
            case "video":
                _video(arguments)
            case "image":
                _image(arguments)
            case "key":
                _key(arguments)
            case "check":
                _check(arguments)
            case "defects":
                _defects(arguments)
    except (AlphaFileError, DecodeError, MatteError) as error:
        print(f"alpha-matte: {error}", file=sys.stderr)
        return 1
    return 0
