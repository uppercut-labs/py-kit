"""Command line entry points: ``uppercut-av-align`` and ``uppercut-speech-edges``."""

from __future__ import annotations

import argparse
import json
import sys

from .align import WINDOW, Alignment, align_files, write_synced
from .speech import Speech, describe


def report(found: Alignment) -> list[str]:
    """The lines the command prints for an alignment."""
    lines = [f"recording {w.at:9.2f} s  offset {w.offset:+.4f} s  match {w.score:.2f}" for w in found.windows]
    lines.append(f"{found.kind}: offset {found.offset:+.4f} s, drift {found.ppm:+.1f} ppm, worst window {found.residual * 1000:.1f} ms off")
    lines += [f"NO PICTURE for {a:.2f}-{b:.2f} s of the recording ({b - a:.2f} s)" for a, b in found.recording_only]
    lines += [f"no recording for {a:.2f}-{b:.2f} s of the picture" for a, b in found.reference_only]
    if found.kind == "uneven":
        before, after = found.jump
        lines.append(f"the offset changes by {after.offset - before.offset:+.3f} s between {before.at:.1f} and {after.at + WINDOW:.1f} s "
                     "of the recording: split it there and line up each part")
    return lines


def align_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="uppercut-av-align",
        description="Line up a separate recording with a camera file by their sound. Exit 1 when the two clocks jump.",
    )
    ap.add_argument("reference", help="the camera file, with its own scratch sound")
    ap.add_argument("recording", help="the separate microphone recording")
    ap.add_argument("--json", help="write the alignment here")
    ap.add_argument("--out", help="write the camera's picture with the recording lined up under it")
    ap.add_argument("--reference-stream", type=int, default=0, help="audio stream of the camera file (0)")
    ap.add_argument("--recording-stream", type=int, default=0, help="audio stream of the recording (0)")
    args = ap.parse_args(argv)
    try:
        found = align_files(args.reference, args.recording, reference_stream=args.reference_stream, recording_stream=args.recording_stream)
        print("\n".join(report(found)))
        if args.json:
            with open(args.json, "w", encoding="utf-8") as f:
                json.dump(found.to_dict(), f, indent=1)
        if found.kind == "uneven":
            return 1
        if args.out:
            write_synced(args.reference, args.recording, found, args.out, recording_stream=args.recording_stream)
            print(f"wrote {args.out}: the picture as it was, the recording in sync")
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"uppercut-av-align: {exc}", file=sys.stderr)
        return 1
    return 0


def _span(text: str) -> tuple[float, float]:
    try:
        a, b = text.split("-")
        return float(a), float(b)
    except ValueError:
        raise argparse.ArgumentTypeError("a range must look like 12.0-15.5") from None


def speech_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="uppercut-speech-edges",
        description="Print where speech starts and stops, measured on pitch. With ranges, draw each 10 ms frame of them.",
    )
    ap.add_argument("media")
    ap.add_argument("ranges", nargs="*", type=_span, metavar="A-B", help="seconds to draw, such as 12.0-15.5")
    ap.add_argument("--min-pause", type=float, default=0.15, help="a shorter pause is part of the speech around it (0.15 s)")
    args = ap.parse_args(argv)
    try:
        speech = Speech.load(args.media)
    except (RuntimeError, OSError) as exc:
        print(f"uppercut-speech-edges: {exc}", file=sys.stderr)
        return 1
    if not args.ranges:
        print("\n".join(f"{a:.2f}-{b:.2f}" for a, b in speech.runs(0, speech.duration, args.min_pause)))
    for a, b in args.ranges:
        print(f"== {a:.2f}-{b:.2f}")
        print("\n".join(describe(speech, a, b)))
    return 0


if __name__ == "__main__":
    raise SystemExit(align_main())
