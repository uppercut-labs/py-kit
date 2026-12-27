"""Command line: detect, grid, align, cuts, events and bed."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .align import align, chance, cut_times, variety
from .bed import STYLES, SCALES, generate_bed, parse_sections, write_bed
from .audio import read_audio
from .detect import DRIFT_MS, detect, grid_from_detection
from .events import check_events, read_events
from .grid import load_grid, make_grid, save_grid
from .rhythm import plan_cuts


def _read_json(path: str) -> object:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _detect(args: argparse.Namespace) -> int:
    result = detect(args.audio, backend=args.backend, bpm_hint=args.bpm_hint)
    if args.backend != "librosa" and not result["stable"]:
        try:  # no constant tempo: librosa's tracked beats, when it is installed
            result = detect(args.audio, backend="librosa", bpm_hint=args.bpm_hint)
            print("no constant tempo in this audio: beats are the tracked ones")
        except ImportError:
            print(f"no constant tempo (confidence {result['confidence']}): the grid is a best fit only")
    print(
        f"tempo {result['tempo']} BPM, {len(result['beats'])} beats, "
        f"downbeat phase {result['downbeat_phase']}, {len(result['onsets'])} onsets"
    )
    if result.get("doubled_from"):
        print(f"  half-time: {result['doubled_from']} BPM had onsets between its beats (--bpm-hint keeps another)")
    parts = result.get("sections", [])
    if len(parts) > 1:
        print(f"{len(parts)} tempo sections, each on its own grid:")
        for s in parts:
            print(f"  {_clock(s['start'])} to {_clock(s['end'])}  {s['bpm']:g} BPM, {s['speed']:g}x speed")
    moved = result.get("drift") if result.get("stable") else None
    if moved:
        print("drift against the grid: "
              + ", ".join(f"{w['start']:g}s {w['offset_ms']:+.0f}" for w in moved["windows"])
              + f" ms; spread {moved['spread_ms']:g} ms")
        if moved["spread_ms"] > DRIFT_MS:
            print(f"  DRIFT over {DRIFT_MS:g} ms: the tempo wanders; --backend librosa follows each beat")
    if args.json:
        extra = {k: result[k] for k in ("audio", "energy", "onsets", "drift", "stable") if k in result}
        save_grid({**grid_from_detection(result, args.fps), "tempo": result["tempo"],
                   "downbeat_phase": result["downbeat_phase"], **extra}, args.json)
    return 0


def _print_chance(cuts: object, beats: object, args: argparse.Namespace, half: bool, what: str) -> None:
    r = chance(cuts, beats, args.tolerance_ms, half, args.auto_offset)  # type: ignore[arg-type]
    verdict = "above chance" if r.above_chance else "AT CHANCE: a random placement of these cuts does about as well"
    print(f"chance baseline ({what}): {r.hits}/{r.scored} within {args.tolerance_ms:g} ms; slid copies average "
          f"{r.mean_slid:.1f}/{r.scored} (percentile {r.percentile:.0f}) -> {verdict}")


def _align(args: argparse.Namespace) -> int:
    cuts = _read_json(args.cuts)
    failed = False
    if args.beats:
        grid = load_grid(args.beats)
        report = align(cuts, grid, args.tolerance_ms, args.half, args.auto_offset)  # type: ignore[arg-type]
        if args.auto_offset:
            print(f"global offset removed: {report.offset_ms:+.1f} ms")
        for r in report.results:
            print(f"cut {r.cut:8.3f}s  delta {r.delta_ms:+7.1f} ms  residual {r.residual_ms:+7.1f} ms  "
                  f"{'ok' if r.ok else 'MISS'}")
        print(f"{len(report.results) - report.misses}/{len(report.results)} cuts within {args.tolerance_ms:g} ms")
        _print_chance(cuts, grid, args, args.half, "half-beat grid" if args.half else "beat grid")
        failed = not report.all_ok
    if args.hits:
        strong = [h["t"] for h in _read_json(args.hits)["hits"] if h["w"] >= args.floor]  # type: ignore[index]
        times = cut_times(cuts)  # type: ignore[arg-type]
        on = [c for c in times if strong and min(abs(c - t) for t in strong) <= args.tolerance_ms / 1000]
        print(f"{len(on)}/{len(times)} cuts on a hit weighing {args.floor:g} or more")
        if strong:
            _print_chance(cuts, strong, args, False, "weighted hits")
        if not args.beats:
            failed = len(on) < len(times)
    cv, shots = variety(cuts)  # type: ignore[arg-type]
    print(f"shot length variation (CV) {cv:.2f} over {shots} shots")
    if not args.auto_offset and shots >= 5 and cv < args.min_cv:
        lengths = sorted(cut_times(cuts))  # type: ignore[arg-type]
        print(f"MISS  every shot is about {(lengths[-1] - lengths[0]) / shots:.2f} s (CV {cv:.2f}, needs "
              f"{args.min_cv:g}): a mechanical cut. Fix: choose the cuts from weighted hits with the cuts command")
        failed = True
    return 1 if failed else 0


def _cuts(args: argparse.Namespace) -> int:
    data = _read_json(args.hits)
    hits = data["hits"]  # type: ignore[index]
    start_text, _, end_text = args.window.partition(":")
    start = float(start_text or 0)
    end = float(end_text) if end_text else hits[-1]["t"] + data.get("bar", 2.0) / 4  # type: ignore[union-attr]
    shortest, target, longest = (float(x) for x in args.shot.split(":"))
    chosen = plan_cuts(hits, start, end, shortest, target, longest, args.floor, args.fps, args.seed)
    for c in chosen:
        print(f"cut {c['t']:8.3f}s  on {c['on']} (weight {c['w']:g})")
    edges = [start, *[c["t"] for c in chosen], end]
    lengths = [b - a for a, b in zip(edges, edges[1:])]
    mean = sum(lengths) / len(lengths)
    cv = (sum((x - mean) ** 2 for x in lengths) / len(lengths)) ** 0.5 / mean
    print(f"{len(chosen)} cuts, shots {min(lengths):.2f}-{max(lengths):.2f} s, CV {cv:.2f}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"window": [start, end], "shot": [shortest, target, longest], "cuts": chosen}, indent=1),
            encoding="utf-8",
        )
    return 0


def _events(args: argparse.Namespace) -> int:
    y, sr = read_audio(args.audio)
    events = read_events(_read_json(args.events))  # type: ignore[arg-type]
    failed = 0
    for r in check_events(y, sr, events, args.tolerance, args.min_rise):
        what = "rise" if r.at == "onset" else "peak"
        if r.ok:
            print(f"event {r.id} at {r.t:.3f} s: {what} of {r.db} dB at {r.found_t:.3f} s  OK")
            continue
        failed += 1
        where = ("no sound steps up within 3 s of it" if r.found_t is None
                 else f"the nearest is at {r.found_t:.3f} s ({(r.found_t - r.t) * 1000:+.0f} ms)")
        print(f"event {r.id} at {r.t:.3f} s: no {what} there ({r.db} dB); {where}  FAIL. "
              f"Fix: put a sound at {r.t:.3f} s in the mix, or move the picture to the sound.")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="uppercut-beat-grid", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("detect", help="detect tempo, beats and downbeats in an audio file")
    d.add_argument("audio")
    d.add_argument("--backend", choices=["fit", "librosa-fit", "librosa"], default="fit")
    d.add_argument("--bpm-hint", type=float)
    d.add_argument("--fps", type=float, default=60.0)
    d.add_argument("--json", help="write the grid (with frame indices) to this path")

    g = sub.add_parser("grid", help="make a grid for a known tempo")
    g.add_argument("--bpm", type=float, required=True)
    g.add_argument("--duration", type=float, required=True)
    g.add_argument("--offset", type=float, default=0.0)
    g.add_argument("--fps", type=float, default=60.0)
    g.add_argument("--json")

    a = sub.add_parser("align", help="check cuts against a grid; exit 1 when any cut misses")
    a.add_argument("--cuts", required=True, help='JSON: a list, or {"cuts": [...]}')
    a.add_argument("--beats", help="grid JSON from detect or grid")
    a.add_argument("--hits", help="weighted hits JSON: also report (or, without --beats, require) cuts on them")
    a.add_argument("--floor", type=float, default=0.6, help="smallest hit weight that counts")
    a.add_argument("--min-cv", type=float, default=0.0,
                   help="fail 5 or more shots whose lengths vary less than this (0: report only)")
    a.add_argument("--tolerance-ms", type=float, default=17.0)
    a.add_argument("--half", action="store_true")
    a.add_argument("--auto-offset", action="store_true")

    c = sub.add_parser("cuts", help="choose cut times from weighted hits")
    c.add_argument("--hits", required=True, help='JSON: {"hits": [{"t", "w", "kinds"}]}')
    c.add_argument("--window", default="0:", help="START:END seconds")
    c.add_argument("--shot", default="0.8:1.7:3.45", help="MIN:TARGET:MAX shot length in seconds")
    c.add_argument("--floor", type=float, default=0.6)
    c.add_argument("--fps", type=float, default=60.0)
    c.add_argument("--seed", type=int, default=0)
    c.add_argument("--json")

    e = sub.add_parser("events", help="is there a sound on each event time; exit 1 when one is missing")
    e.add_argument("audio")
    e.add_argument("--events", required=True, help="JSON: a list, or {events|cues: [...]}, each with t")
    e.add_argument("--tolerance", type=float, default=0.034, help="seconds")
    e.add_argument("--min-rise", type=float, default=6.0, help="dB")

    b = sub.add_parser("bed", help="render a beat-synced music bed")
    b.add_argument("--bpm", type=float, required=True)
    b.add_argument("--sections", required=True, help="name:bars pairs, e.g. intro:2,build:4,drop:4")
    b.add_argument("--out", required=True, help="output base path (no extension)")
    b.add_argument("--style", choices=list(STYLES), default="pulse")
    b.add_argument("--key", default="A")
    b.add_argument("--scale", choices=list(SCALES), default="minor")
    b.add_argument("--seed", type=int, default=3)
    b.add_argument("--fps", type=float, default=60.0)
    b.add_argument("--end-hit", action="store_true")
    b.add_argument("--gaps", default="", help="comma-separated beat indices preceded by half a beat of silence")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "detect":
            return _detect(args)
        if args.cmd == "grid":
            grid = make_grid(args.bpm, args.duration, args.offset, args.fps)
            print(f"{args.bpm} BPM, {grid['frames_per_beat']} frames/beat at {args.fps} fps, {len(grid['beats'])} beats")
            if args.json:
                save_grid(grid, args.json)
            return 0
        if args.cmd == "align":
            if not (args.beats or args.hits):
                parser.error("align needs --beats or --hits")
            return _align(args)
        if args.cmd == "cuts":
            return _cuts(args)
        if args.cmd == "events":
            return _events(args)
        gaps = [int(x) for x in args.gaps.split(",") if x.strip()]
        bed = generate_bed(args.bpm, parse_sections(args.sections), args.style, args.key, args.scale,
                           args.seed, args.fps, args.end_hit, gaps)
        paths = write_bed(bed, args.out)
        print(f"{args.bpm} BPM, {len(bed.grid['beats'])} beats -> {paths['mix']}, {paths['grid']}")
        return 0
    except (ValueError, ImportError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
