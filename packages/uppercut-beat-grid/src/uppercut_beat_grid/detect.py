"""Tempo, beat and downbeat detection.

The default backend is NumPy only: a spectral-flux onset envelope, then a grid search over
tempo and phase with an octave prior, refined by least squares. The `librosa` backend uses
librosa's beat tracker and needs `pip install uppercut-beat-grid[librosa]`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .audio import read_audio
from .numba_cache import prepare_numba_cache
from .sections import tempo_sections

ANALYSIS_RATE = 22050
MIN_CONFIDENCE = 3.0
HALF_TIME_BELOW = 80.0  # a reading under this is checked at double tempo (music at 130-160 BPM reads as 65-80)
HALF_TIME_EVIDENCE = 0.65  # doubled when the doubled grid scores this share of the slow one
DRIFT_MS = 20.0  # a wider spread of per-window offsets than this is tempo drift


def onset_envelope(y: np.ndarray, sr: int, hop_seconds: float = 0.003) -> tuple[np.ndarray, float]:
    """Spectral-flux onset strength. Returns `(envelope, seconds_per_frame)`.

    The signal is decimated to about 22 kHz, short-time spectra are log-compressed, and the
    positive change between consecutive frames is summed across frequency.
    """
    y = np.asarray(y, dtype=np.float64)
    factor = max(1, int(sr // ANALYSIS_RATE))
    if factor > 1:
        usable = len(y) // factor * factor
        y = y[:usable].reshape(-1, factor).mean(axis=1)
    rate = sr / factor
    n_fft = 512
    y = np.concatenate([np.zeros(n_fft // 2), y])  # centre each frame on its time stamp
    hop = max(1, int(round(hop_seconds * rate)))
    if len(y) < n_fft + hop:
        raise ValueError("audio is too short to analyse")
    window = np.hanning(n_fft)
    frames = 1 + (len(y) - n_fft) // hop
    env = np.zeros(frames)
    step = 1500
    for start in range(0, frames, step):
        stop = min(frames, start + step)
        first = max(start - 1, 0)  # one frame of overlap so the change across a chunk edge is counted
        idx = (np.arange(first, stop) * hop)[:, None] + np.arange(n_fft)[None, :]
        mag = np.log1p(80.0 * np.abs(np.fft.rfft(y[idx] * window, axis=1)) / n_fft)
        env[first + 1 : stop] = np.maximum(np.diff(mag, axis=0), 0).sum(axis=1)
    return env, hop / rate


def _sliding_max(x: np.ndarray, width: int) -> np.ndarray:
    pad = width // 2
    padded = np.pad(x, pad, mode="constant")
    return np.lib.stride_tricks.sliding_window_view(padded, width).max(axis=1)[: len(x)]


def _estimate_bpm(env: np.ndarray, hs: float, low: float = 60.0, high: float = 200.0) -> float:
    e = env - env.mean()
    spectrum = np.fft.rfft(e, 2 * len(e))
    ac = np.fft.irfft(spectrum * np.conj(spectrum))[: len(e)]
    lags = np.arange(len(ac)) * hs
    ok = (lags >= 60.0 / high) & (lags <= 60.0 / low)
    if not ok.any():
        return 120.0
    bpm = 60.0 / np.maximum(lags[ok], 1e-9)
    weight = np.exp(-0.5 * np.log2(bpm / 120.0) ** 2)
    return float(bpm[int(np.argmax(ac[ok] * weight))])


def fit_tempo(
    env: np.ndarray, hop_seconds: float, bpm_hint: float | None = None, estimate_bpm: float | None = None
) -> dict[str, Any]:
    """Fit a constant tempo and phase to an onset envelope.

    Returns `{bpm, period, phase, confidence, stable, estimate_bpm, octaves, doubled_from,
    fit_residual_ms}`. `period` and `phase` are in seconds: beat k falls at `phase + k * period`.
    With `bpm_hint` only that tempo is searched; without it half, two thirds, one, three halves
    and twice the estimate compete (trackers read a 142 BPM song as 71 or 95) and a prior around
    120 BPM chooses between them. A winner under 80 BPM is a half-time reading when the grid at
    double the tempo scores at least 0.65 of it, meaning onsets sit between its beats: the doubled
    grid is used and `doubled_from` holds the slow one. Every slow beat is on the doubled grid.
    `estimate_bpm` replaces the built-in autocorrelation estimate (for another tracker's).
    `confidence` is the fitted score relative to the envelope's average peak level; `stable`
    means it passed 3.0.
    """
    hs = hop_seconds
    env = np.asarray(env, dtype=np.float64)
    if len(env) < 8:
        raise ValueError("onset envelope is too short")
    length = len(env) * hs
    mx = _sliding_max(env, 2 * int(round(0.010 / hs)) + 1)
    base = float(mx.mean()) or 1e-9
    est = bpm_hint or estimate_bpm or _estimate_bpm(env, hs)

    def scores(period: float, phases: np.ndarray) -> np.ndarray:
        k = np.arange(int(length / period) + 1)
        bt = phases[:, None] + k[None, :] * period
        ok = bt < length - 0.011
        v = np.where(ok, mx[np.clip(np.round(bt / hs).astype(int), 0, len(mx) - 1)], 0)
        return v.sum(1) / np.maximum(ok.sum(1), 1)

    def search(bpm0: float, span: float = 0.05) -> dict[str, Any]:
        t0 = 60.0 / bpm0
        best = (-1.0, t0, 0.0)
        for period in np.arange(t0 * (1 - span), t0 * (1 + span), t0 * 2e-4):
            phases = np.arange(0, period, 0.002)
            s = scores(period, phases)
            i = int(np.argmax(s))
            if s[i] > best[0]:
                best = (float(s[i]), float(period), float(phases[i]))
        bpm = 60.0 / best[1]
        prior = 1.0 if bpm_hint else float(np.exp(-0.5 * np.log2(bpm / 120.0) ** 2))
        return {
            "bpm": round(bpm, 3),
            "score": round(best[0], 4),
            "confidence": round(best[0] / base, 2),
            "prior": round(prior, 3),
            "period": best[1],
            "phase": best[2],
        }

    cands = [search(est * m) for m in ((1.0,) if bpm_hint else (0.5, 2 / 3, 1.0, 1.5, 2.0))]
    pick = max(cands, key=lambda c: c["score"] * c["prior"])
    doubled_from = None
    if not bpm_hint and pick["bpm"] < HALF_TIME_BELOW:
        twice = search(pick["bpm"] * 2, 0.01)
        if twice["score"] >= HALF_TIME_EVIDENCE * pick["score"] and twice["confidence"] >= MIN_CONFIDENCE:
            doubled_from, pick = pick["bpm"], twice
            if all(abs(c["bpm"] - twice["bpm"]) > 0.5 for c in cands):
                cands.append(twice)
    period, phase = pick["period"], pick["phase"]
    resid_ms = None
    for _ in range(2):  # least-squares refinement on the envelope peak nearest each beat
        k = np.arange(int((length - phase) / period))
        bt = phase + k * period
        lo = np.clip(np.round((bt - 0.025) / hs).astype(int), 0, len(env) - 1)
        w = int(round(0.05 / hs)) + 1
        idx = np.clip(lo[:, None] + np.arange(w)[None, :], 0, len(env) - 1)
        j = idx[np.arange(len(k)), np.argmax(env[idx], 1)]
        pt, pv = j * hs, env[j]
        keep = pv >= np.median(pv)
        if keep.sum() < 4:
            break
        sw = np.sqrt(pv[keep])
        a = np.stack([np.ones(keep.sum()), k[keep]], 1) * sw[:, None]
        (p0, p1), *_ = np.linalg.lstsq(a, pt[keep] * sw, rcond=None)
        if abs(p1 - period) > 0.005 * period:  # refinement only nudges
            break
        period, phase = float(p1), float(p0) % float(p1)
        resid_ms = float(np.median(np.abs(pt[keep] - (p0 + p1 * k[keep]))) * 1000)
    for c in cands:
        c["period"] = round(c["period"], 6)
        c["phase"] = round(c["phase"], 4)
    return {
        "bpm": round(60.0 / period, 3),
        "period": round(period, 6),
        "phase": round(phase, 4),
        "confidence": pick["confidence"],
        "stable": pick["confidence"] >= MIN_CONFIDENCE,
        "estimate_bpm": round(est, 2),
        "octaves": cands,
        "doubled_from": doubled_from,
        "fit_residual_ms": None if resid_ms is None else round(resid_ms, 1),
    }


def _onset_strength(librosa: Any, y: np.ndarray, sr: int, hop: int, block: int = 4096) -> np.ndarray:
    """`librosa.onset.onset_strength(y, aggregate=np.median)` with the spectra computed a block at a time."""
    n_fft = 2048
    mel = librosa.filters.mel(sr=sr, n_fft=n_fft)
    window = librosa.filters.get_window("hann", n_fft, fftbins=True).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(y, n_fft // 2), n_fft)[::hop][: 1 + len(y) // hop]
    power = np.empty((mel.shape[0], len(frames)), np.float32)
    for a in range(0, len(frames), block):
        power[:, a : a + block] = mel @ (np.abs(np.fft.rfft(frames[a : a + block] * window, axis=1)) ** 2).T
    return librosa.onset.onset_strength(S=librosa.power_to_db(power), sr=sr, hop_length=hop, aggregate=np.median)


def _tempo_estimate(librosa: Any, env: np.ndarray, sr: int, hop: int, block: int = 512) -> float:
    """`librosa.feature.tempo` from a running mean: its tempogram takes about 5 GB for four minutes at this hop."""
    size = int(librosa.time_to_frames(8.0, sr=sr, hop_length=hop))
    padded = np.pad(np.asarray(env, np.float64), size // 2, mode="linear_ramp", end_values=0)
    frames = np.lib.stride_tricks.sliding_window_view(padded, size)[: len(env)][:: max(1, round(0.1 * sr / hop))]
    window, total = librosa.filters.get_window("hann", size, fftbins=True), np.zeros(size)
    for a in range(0, len(frames), block):
        spectrum = np.fft.rfft(frames[a : a + block] * window, 2 * size, axis=1)
        similar = np.fft.irfft(np.abs(spectrum) ** 2, 2 * size, axis=1)[:, :size]
        total += (similar / np.maximum(np.abs(similar).max(axis=1, keepdims=True), 1e-30)).sum(axis=0)
    bpms = librosa.tempo_frequencies(size, hop_length=hop, sr=sr)
    prior = -0.5 * np.log2(bpms / 120.0) ** 2
    prior[: int(np.argmax(bpms < 320))] = -np.inf
    return float(bpms[int(np.argmax(np.log1p(1e6 * total / len(frames)) + prior))])


def fit_tempo_librosa(y: np.ndarray, sr: int, bpm_hint: float | None = None) -> tuple[dict[str, Any], np.ndarray, float]:
    """`fit_tempo` on librosa's median onset envelope and tempo estimate (needs the `librosa` extra).

    The median across frequency keeps a dense full mix readable where the NumPy envelope finds no
    stable tempo. Returns `(fit, envelope, seconds_per_frame)`; `fit["estimate_bpm"]` is librosa's.
    """
    librosa = _import_librosa()
    y = np.asarray(y, dtype=np.float32)
    hop = max(1, int(round(sr * 128 / 44100)))
    env = _onset_strength(librosa, y, sr, hop)
    estimate = bpm_hint or _tempo_estimate(librosa, env, sr, hop)
    return fit_tempo(env, hop / sr, bpm_hint, estimate), env, hop / sr


def drift(env: np.ndarray, hop_seconds: float, period: float, phase: float, window: float = 10.0) -> dict[str, Any]:
    """Where the onsets sit against a constant grid, per window of the track.

    Returns `{window_s, windows: [{start, offset_ms}], spread_ms}`. A steady recording keeps one
    offset (spread under 5 ms on a click track); a tempo that moves walks it. Over 20 ms
    (`DRIFT_MS`) means the constant grid does not hold across the whole track.

    An offset is read modulo half a beat, since a section whose loudest onsets are its off-beats is
    syncopation. `spread_ms` is taken over a three-window running median: drift is a walk across
    windows, while a sparse intro or one busy fill is a single window.
    """
    hs = hop_seconds
    env = np.asarray(env, dtype=np.float64)
    mx = _sliding_max(env, 3)
    length = len(env) * hs
    shifts = np.arange(-period / 2, period / 2, 0.002)
    out, previous = [], None
    half = period / 2
    for start in np.arange(0, length, window):
        k = np.arange(np.ceil((start - phase) / period), (min(start + window, length - 0.02) - phase) / period)
        if len(k) < 4:
            continue
        bt = phase + k * period
        score = mx[np.clip(np.round((bt[None, :] + shifts[:, None]) / hs).astype(int), 0, len(mx) - 1)].sum(1)
        offset = float(shifts[int(np.argmax(score))])
        w = int(round(0.015 / hs))
        residuals = []
        for t in bt + offset:  # the onset peak nearest each shifted beat: the median residual refines
            i = int(round(t / hs))
            if w <= i < len(env) - w and env[i - w : i + w + 1].max() > 0:
                residuals.append((i - w + int(np.argmax(env[i - w : i + w + 1]))) * hs - t)
        offset += float(np.median(residuals)) if residuals else 0.0
        offset += round(((previous or 0.0) - offset) / half) * half  # the step nearest the last
        previous = offset
        out.append({"start": round(float(start), 1), "offset_ms": round(offset * 1000, 1)})
    offsets = [w_["offset_ms"] for w_ in out]
    if len(offsets) >= 3:
        offsets = [float(np.median(offsets[i - 1 : i + 2])) for i in range(1, len(offsets) - 1)]
    return {"window_s": window, "windows": out, "spread_ms": round(max(offsets) - min(offsets), 1) if offsets else 0.0}


def pick_downbeat_phase(env: np.ndarray, hop_seconds: float, beats: np.ndarray, beats_per_bar: int = 4) -> int:
    """Which of the first `beats_per_bar` beats starts a bar: the phase whose beats carry the
    most onset strength. Returns 0 when there are too few beats to vote."""
    if len(beats) < beats_per_bar:
        return 0
    w = 3
    idx = np.clip(np.round(beats / hop_seconds).astype(int), 0, len(env) - 1)
    strength = np.array([env[max(i - w, 0) : i + w + 1].max() for i in idx])
    votes = [strength[p::beats_per_bar].mean() for p in range(beats_per_bar)]
    return int(np.argmax(votes))


def _onset_peaks(env: np.ndarray, hs: float) -> list[float]:
    if len(env) < 3:
        return []
    threshold = env.mean() + env.std()
    is_peak = (env[1:-1] > env[:-2]) & (env[1:-1] >= env[2:]) & (env[1:-1] > threshold)
    times = (np.flatnonzero(is_peak) + 1) * hs
    keep: list[float] = []
    for t in times:
        if not keep or t - keep[-1] >= 0.05:
            keep.append(float(t))
    return keep


def _beat_energy(y: np.ndarray, sr: int, beats: np.ndarray) -> list[float]:
    out = []
    for i, b in enumerate(beats):
        end = beats[i + 1] if i + 1 < len(beats) else b + 0.5
        seg = y[int(b * sr) : int(end * sr)]
        out.append(float(np.sqrt(np.mean(seg**2))) if len(seg) else 0.0)
    peak = max(out) if out else 0.0
    return [round(e / peak, 3) if peak else 0.0 for e in out]


def _section_beats(section: dict[str, float], end: float) -> np.ndarray:
    beats = section["phase"] + np.arange(max(0, int((end - section["phase"]) / section["period"]) + 1)) * section["period"]
    return beats[beats < end]


def _section_drift(env: np.ndarray, hs: float, parts: list[dict[str, float]]) -> dict[str, Any]:
    """`drift` of each section against its own grid; the spread is the widest one's."""
    found = [(s["start"], drift(env[int(s["start"] / hs) : int(s["end"] / hs)], hs, s["period"], s["phase"] - s["start"])) for s in parts]
    return {"window_s": found[0][1]["window_s"], "spread_ms": max(d["spread_ms"] for _, d in found),
            "windows": [{**w, "start": round(w["start"] + at, 1)} for at, d in found for w in d["windows"]]}


def detect(
    audio: str | Path | np.ndarray,
    sr: int | None = None,
    backend: str = "fit",
    bpm_hint: float | None = None,
    beats_per_bar: int = 4,
    sections: bool = True,
) -> dict[str, Any]:
    """Detect tempo, beats and downbeats, section by section.

    `audio` is a file path or a mono sample array (then `sr` is required). `backend` is
    `"fit"` (NumPy), `"librosa-fit"` (the same constant fit on librosa's onset envelope, for a
    dense mix) or `"librosa"` (librosa's tracked beats, for a tempo that is not constant). Returns `{audio, duration, backend, tempo, beats,
    beats_per_bar, downbeat_phase, downbeats, energy, onsets}` plus, for the fit backend,
    `phase`, `period`, `confidence`, `stable`, `doubled_from`, `sections`, `drift` and `fit`. Times
    are seconds. A song whose tempo changes part way (a slowed intro, a second beat) gets a grid for
    each part: `sections` lists them as `tempo_sections` does, `beats` and `downbeats` follow them,
    and `tempo`, `period` and `phase` are the longest one's. `sections=False` keeps one grid throughout. The librosa backend's tempo is the slope of its tracked beats, not librosa's own
    value, which comes from a fixed set of bins (143.55 for a 142.01 BPM song). The detected tempo
    can be off by a factor of two; pass `bpm_hint` to pin it.
    """
    if backend not in ("fit", "librosa", "librosa-fit"):
        raise ValueError("backend must be 'fit', 'librosa-fit' or 'librosa'")
    if isinstance(audio, (str, Path)):
        label = Path(audio).name
        if backend != "fit":
            y, rate = _load_librosa(audio)
        else:
            y, rate = read_audio(audio)
    else:
        if sr is None:
            raise ValueError("sr is required when audio is an array")
        label, y, rate = "", np.asarray(audio, dtype=np.float64), int(sr)
    duration = len(y) / rate
    env, hs = onset_envelope(y, rate)
    result: dict[str, Any] = {"audio": label, "duration": round(duration, 3), "backend": backend}
    if backend == "librosa":
        beats, tempo = _librosa_beats(y, rate, bpm_hint)
    else:
        if backend == "librosa-fit":
            fit, grid_env, grid_hs = fit_tempo_librosa(y, rate, bpm_hint)
        else:
            fit, grid_env, grid_hs = fit_tempo(env, hs, bpm_hint), env, hs
        parts = tempo_sections(grid_env, grid_hs, fit) if sections and fit["stable"] else [
            {"start": 0.0, "end": round(duration, 2), "bpm": fit["bpm"], "period": fit["period"], "phase": fit["phase"], "speed": 1.0}]
        main = max(parts, key=lambda s: s["end"] - s["start"])
        starts = [_section_beats(s, duration if s is parts[-1] else s["end"]) for s in parts]
        for i in range(len(starts) - 1):  # two grids can put a beat each side of their border: keep the one that starts the new part
            if len(starts[i + 1]):
                starts[i] = starts[i][starts[i] < starts[i + 1][0] - 0.5 * parts[i]["period"]]
        beats, tempo = np.concatenate(starts), main["bpm"]
        result.update(
            {"phase": main["phase"], "period": main["period"], "confidence": fit["confidence"],
             "stable": fit["stable"], "doubled_from": fit["doubled_from"], "sections": parts,
             "drift": _section_drift(grid_env, grid_hs, parts), "fit": fit}
        )
    groups = [beats] if backend == "librosa" else starts
    phases = [pick_downbeat_phase(env, hs, g, beats_per_bar) for g in groups]
    downbeats = np.concatenate([g[p::beats_per_bar] for g, p in zip(groups, phases)])
    result.update(
        {
            "tempo": round(float(tempo), 3),
            "beats": [round(float(b), 3) for b in beats],
            "beats_per_bar": beats_per_bar,
            "downbeat_phase": phases[0],
            "downbeats": [round(float(b), 3) for b in downbeats],
            "energy": _beat_energy(y, rate, beats),
            "onsets": [round(t, 3) for t in _onset_peaks(env, hs)],
        }
    )
    return result


def _import_librosa() -> Any:
    prepare_numba_cache()
    try:
        import librosa
    except ImportError as error:
        raise ImportError("the librosa backend needs: pip install uppercut-beat-grid[librosa]") from error
    return librosa


def _load_librosa(path: str | Path) -> tuple[np.ndarray, int]:
    librosa = _import_librosa()
    y, sr = librosa.load(str(path), sr=22050, mono=True)
    return np.asarray(y, dtype=np.float64), int(sr)


def _librosa_beats(y: np.ndarray, sr: int, bpm_hint: float | None) -> tuple[np.ndarray, float]:
    librosa = _import_librosa()
    kwargs: dict[str, Any] = {"y": y.astype(np.float32), "sr": sr, "units": "frames"}
    if bpm_hint:
        kwargs["start_bpm"] = bpm_hint
    tempo, frames = librosa.beat.beat_track(**kwargs)
    beats = np.asarray(librosa.frames_to_time(frames, sr=sr))
    if len(beats) > 1:  # librosa's tempo is binned; the tracked beats' slope is not
        tempo = 60.0 / np.polyfit(np.arange(len(beats)), beats, 1)[0]
    return beats, float(np.atleast_1d(tempo)[0])


def grid_from_detection(result: dict[str, Any], fps: float = 60.0) -> dict[str, Any]:
    """Turn a `detect` result into a grid dict with frame indices, bars and beats-in-bar.

    Bar numbering starts at the first detected downbeat; earlier beats get bar 0.
    """
    from .grid import frame_index

    bpb = int(result.get("beats_per_bar", 4))
    ones = set(result["downbeats"])
    is_one = [t in ones for t in result["beats"]]
    beats, bar = [], 0
    for i, t in enumerate(result["beats"]):
        bar += is_one[i]
        ahead = next((n for n in range(1, bpb) if any(is_one[i + n : i + n + 1])), None)
        since = next((n for n in range(bpb) if i - n >= 0 and is_one[i - n]), None)
        place = 1 + since if since is not None else bpb + 1 - ahead if ahead else 1  # a pickup counts toward the bar it opens
        beats.append({"i": i, "t": t, "bar": bar, "beat": place, "frame": frame_index(t, fps)})
    return {
        "bpm": result["tempo"],
        "seconds_per_beat": round(60.0 / result["tempo"], 6),
        "fps": fps,
        "frames_per_beat": round(60.0 / result["tempo"] * fps, 4),
        "beats_per_bar": bpb,
        "duration": result["duration"],
        **({"sections": result["sections"]} if "sections" in result else {}),
        "beats": beats,
        "downbeats": result["downbeats"],
    }
