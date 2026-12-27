import json
import os
import subprocess
import sys
import wave

import numpy as np
import pytest

from uppercut_beat_grid import (
    align,
    beat_times,
    chance,
    check_events,
    cut_times,
    detect,
    drift,
    fit_tempo,
    frame_index,
    generate_bed,
    grid_from_detection,
    load_grid,
    make_grid,
    onset_envelope,
    parse_sections,
    pick_downbeat_phase,
    plan_cuts,
    read_audio,
    read_events,
    save_grid,
    snap_cuts,
    snap_to_grid,
    tempo_sections,
    variety,
    weigh_hits,
    with_half_beats,
    write_bed,
    write_wav24,
)
from uppercut_beat_grid.cli import main as cli_main

SR = 22050


def click_track(bpm, seconds=24.0, offset=0.13, accent_every=4, sr=SR, seed=0):
    """Short noise-burst clicks on every beat, louder on every `accent_every`-th."""
    rng = np.random.default_rng(seed)
    y = np.zeros(int(seconds * sr))
    spb = 60.0 / bpm
    k = 0
    t = offset
    while t < seconds - 0.1:
        n = int(0.012 * sr)
        burst = rng.standard_normal(n) * np.exp(-np.arange(n) / (0.003 * sr))
        amp = 1.0 if (accent_every and k % accent_every == 0) else 0.45
        i = int(round(t * sr))
        y[i : i + n] += burst[: len(y) - i] * amp
        t += spb
        k += 1
    return y / np.abs(y).max() * 0.8


def phase_error_ms(found_phase, period, true_phase):
    d = (found_phase - true_phase + period / 2) % period - period / 2
    return abs(d) * 1000


# ---- grid -------------------------------------------------------------------------


def test_make_grid_basic():
    g = make_grid(120, 4.0, offset=0.25, fps=60)
    assert g["seconds_per_beat"] == 0.5 and g["frames_per_beat"] == 30.0
    assert [b["t"] for b in g["beats"]] == [0.25 + 0.5 * i for i in range(8)]
    assert g["beats"][0] == {"i": 0, "t": 0.25, "bar": 1, "beat": 1, "frame": 15}
    assert g["beats"][5]["bar"] == 2 and g["beats"][5]["beat"] == 2
    assert g["half_beats"][0] == 0.5


def test_make_grid_beats_per_bar_and_empty():
    g = make_grid(90, 10, beats_per_bar=3)
    assert g["beats"][3]["bar"] == 2 and g["beats"][3]["beat"] == 1
    assert make_grid(120, 1.0, offset=2.0)["beats"] == []


@pytest.mark.parametrize("kwargs", [{"bpm": 0}, {"bpm": 120, "fps": 0}, {"bpm": 120, "beats_per_bar": 0}])
def test_make_grid_errors(kwargs):
    args = {"bpm": 120, "duration": 4.0, **kwargs}
    with pytest.raises(ValueError):
        make_grid(**args)
    with pytest.raises(ValueError):
        make_grid(120, -1)


def test_frame_index_and_beat_times():
    assert frame_index(0.5, 60) == 30
    g = make_grid(120, 2.0)
    assert beat_times(g) == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert beat_times([0.1, {"t": 0.2}]) == [0.1, 0.2]


def test_snap_to_grid():
    beats = [0.0, 0.5, 1.0]
    assert snap_to_grid(0.52, beats) == 0.5
    assert snap_to_grid(0.52, beats, reach=0.05) == 0.5
    assert snap_to_grid(0.7, beats, reach=0.05) is None
    assert snap_to_grid(0.7, []) is None


def test_with_half_beats():
    assert with_half_beats([0.0, 1.0, 2.0]) == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert with_half_beats([1.0]) == [1.0]


def test_save_and_load_grid(tmp_path):
    g = make_grid(100, 3.0)
    save_grid(g, tmp_path / "g.json")
    assert load_grid(tmp_path / "g.json") == g
    (tmp_path / "bad.json").write_text(json.dumps({"x": 1}))
    with pytest.raises(ValueError):
        load_grid(tmp_path / "bad.json")


# ---- align ---------------------------------------------------------------------------


def test_align_reports_hits_and_misses():
    beats = make_grid(120, 10)
    r = align([0.0, 0.51, 1.2, 2.0], beats, tolerance_ms=17)
    assert [x.ok for x in r.results] == [True, True, False, True]
    assert r.misses == 1 and not r.all_ok
    assert r.results[1].delta_ms == pytest.approx(10.0)
    assert r.results[2].nearest == 1.0


def test_align_accepts_cut_formats():
    assert cut_times({"cuts": [{"t": 1.0}, 2.0]}) == [1.0, 2.0]
    r = align({"cuts": [0.5]}, [0.0, 0.5, 1.0])
    assert r.all_ok


def test_align_half_beats():
    beats = [0.0, 1.0, 2.0]
    assert not align([0.5], beats).all_ok
    assert align([0.5], beats, half=True).all_ok


def test_align_auto_offset_removes_constant_lag():
    beats = make_grid(120, 10)
    cuts = [t + 0.040 for t in (0.5, 1.5, 2.5, 3.5)]
    assert not align(cuts, beats, tolerance_ms=17).all_ok
    r = align(cuts, beats, tolerance_ms=17, auto_offset=True)
    assert r.all_ok and r.offset_ms == pytest.approx(40.0)
    assert all(abs(x.residual_ms) < 1e-6 for x in r.results)


def test_align_errors():
    with pytest.raises(ValueError):
        align([1.0], [])
    with pytest.raises(ValueError):
        align([1.0], [0.0], tolerance_ms=-1)
    assert align([], [0.0]).all_ok


def test_snap_cuts():
    beats = [0.0, 0.5, 1.0]
    assert snap_cuts([0.46, 0.9, 3.0], beats) == [0.5, 1.0, 1.0]
    assert snap_cuts([0.46, 3.0], beats, reach=0.1) == [0.5, 3.0]
    assert snap_cuts([0.26], beats, half=True) == [0.25]
    with pytest.raises(ValueError):
        snap_cuts([1.0], [])


# ---- detection (synthetic click tracks, numpy backend) ----------------------------------------


@pytest.mark.parametrize("bpm,offset", [(120, 0.13), (90, 0.31), (140, 0.05)])
def test_fit_tempo_on_click_track(bpm, offset):
    env, hs = onset_envelope(click_track(bpm, offset=offset), SR)
    fit = fit_tempo(env, hs)
    assert fit["bpm"] == pytest.approx(bpm, abs=0.5)
    assert phase_error_ms(fit["phase"], fit["period"], offset) < 15
    assert fit["stable"]


def test_fit_tempo_bpm_hint_fixes_octave():
    env, hs = onset_envelope(click_track(120), SR)
    fit = fit_tempo(env, hs, bpm_hint=60)
    assert fit["bpm"] == pytest.approx(60, abs=0.5)
    assert len(fit["octaves"]) == 1


def test_fit_tempo_rejects_short_envelope():
    with pytest.raises(ValueError):
        fit_tempo(np.zeros(3), 0.003)


def test_detect_beats_downbeats_and_onsets():
    y = click_track(120, seconds=24, offset=0.13)
    r = detect(y, sr=SR)
    assert r["tempo"] == pytest.approx(120, abs=0.5)
    assert r["backend"] == "fit"
    first_down = r["downbeats"][0]
    # accents are on clicks 0, 4, 8...: downbeats sit at 0.13 + 2.0 * k
    assert phase_error_ms(first_down, 2.0, 0.13) < 20
    assert len(r["beats"]) in (47, 48)
    assert len(r["energy"]) == len(r["beats"]) and max(r["energy"]) == 1.0
    assert len(r["onsets"]) >= 40
    assert r["duration"] == pytest.approx(24.0, abs=0.01)


def test_pick_downbeat_phase_votes_on_strength():
    env = np.zeros(2000)
    hs = 0.01
    beats = np.arange(0, 16) * 0.5 + 0.1
    for i, b in enumerate(beats):
        env[int(round(b / hs))] = 3.0 if i % 4 == 2 else 1.0
    assert pick_downbeat_phase(env, hs, beats, 4) == 2
    assert pick_downbeat_phase(env, hs, beats[:2], 4) == 0


def test_detect_from_wav_file(tmp_path):
    y = click_track(100, seconds=16, offset=0.2)
    path = tmp_path / "clicks.wav"
    write_wav24(path, y, SR)
    r = detect(path)
    assert r["tempo"] == pytest.approx(100, abs=0.5)
    assert r["audio"] == "clicks.wav"


def test_detect_errors(tmp_path):
    with pytest.raises(ValueError):
        detect(np.zeros(1000))
    with pytest.raises(ValueError):
        detect(np.zeros(1000), sr=SR, backend="bogus")
    with pytest.raises(ValueError):
        onset_envelope(np.zeros(100), SR)


def test_grid_from_detection_numbers_bars_from_downbeat():
    r = {"tempo": 120.0, "beats": [0.1, 0.6, 1.1, 1.6, 2.1, 2.6], "beats_per_bar": 4, "downbeat_phase": 1,
         "downbeats": [0.6, 2.6], "duration": 3.0}
    g = grid_from_detection(r, fps=60)
    assert g["beats"][0]["bar"] == 0 and g["beats"][1]["bar"] == 1 and g["beats"][1]["beat"] == 1
    assert g["beats"][5]["bar"] == 2 and g["beats"][1]["frame"] == 36


def test_read_audio_roundtrip_and_sample_widths(tmp_path):
    x = np.array([0.0, 0.5, -0.5, 0.99])
    write_wav24(tmp_path / "a.wav", x, 8000)
    y, sr = read_audio(tmp_path / "a.wav")
    assert sr == 8000 and np.allclose(y, x, atol=1e-6)
    with wave.open(str(tmp_path / "b.wav"), "wb") as w:  # 16-bit stereo averages to mono
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(np.array([[16384, 0], [-16384, 0]], dtype="<i2").tobytes())
    y2, _ = read_audio(tmp_path / "b.wav")
    assert np.allclose(y2, [0.25, -0.25])


def test_read_audio_other_format_needs_soundfile(tmp_path):
    p = tmp_path / "x.flac"
    p.write_bytes(b"not audio")
    try:
        import soundfile  # noqa: F401
    except ImportError:
        with pytest.raises(ImportError, match="soundfile"):
            read_audio(p)
    else:
        with pytest.raises(Exception):
            read_audio(p)


def test_write_wav24_rejects_bad_shape(tmp_path):
    with pytest.raises(ValueError):
        write_wav24(tmp_path / "x.wav", np.zeros((4, 3)), 8000)


# ---- bed ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def small_bed():
    return generate_bed(120, "intro:1,build:1,drop:2,outro:1", seed=3, fps=60, rate=16000)


def test_bed_grid_is_frame_indexed_and_exact(small_bed):
    g = small_bed.grid
    assert len(g["beats"]) == 5 * 4
    assert g["beats"][0] == {"i": 0, "t": 0.0, "bar": 1, "beat": 1, "frame": 0, "section": "intro"}
    assert g["beats"][5]["t"] == 2.5 and g["beats"][5]["frame"] == 150
    assert g["downbeats"] == [0.0, 2.0, 4.0, 6.0, 8.0]
    assert [s["name"] for s in g["sections"]] == ["intro", "build", "drop", "outro"]
    assert g["frames_per_beat"] == 30.0


def test_bed_audio_length_level_and_stems(small_bed):
    bed = small_bed
    assert len(bed.mix) == int((10.0 + 0.5) * 16000)
    assert np.abs(bed.mix).max() == pytest.approx(10 ** (-6 / 20), rel=1e-6)
    assert set(bed.stems) == {"drums", "bass", "pad", "arp"}
    assert np.allclose(sum(bed.stems.values()), bed.mix)
    assert np.abs(bed.stems["arp"][: 16000 * 4]).max() == 0  # no arp before the drop
    assert np.abs(bed.stems["arp"]).max() > 0
    assert np.isfinite(bed.mix).all()


def test_bed_is_deterministic_and_seed_sensitive():
    a = generate_bed(100, "groove:1", seed=5, rate=8000)
    b = generate_bed(100, "groove:1", seed=5, rate=8000)
    c = generate_bed(100, "groove:1", seed=6, rate=8000)
    assert np.array_equal(a.mix, b.mix) and a.grid == b.grid
    assert not np.array_equal(a.mix, c.mix)


def test_bed_kick_lands_on_beats():
    bed = generate_bed(120, "groove:2", rate=16000)
    kick = np.abs(bed.stems["drums"])
    for t in (0.0, 0.5, 1.0, 1.5):
        i = int(t * 16000)
        assert kick[i : i + 400].max() > 0.05


def test_bed_end_hit_and_gaps():
    bed = generate_bed(120, "drop:2", end_hit=True, gaps=[4], rate=8000)
    g = bed.grid
    assert g["beats"][-1]["section"] == "end-hit" and g["beats"][-1]["t"] == 4.0
    assert g["duration"] == 6.5 and g["music_end"] == 4.0
    assert len(bed.mix) == int(6.5 * 8000)
    # half a beat before beat 4 (1.75 s to 2.0 s) is silent in every stem
    lo, hi = int(1.76 * 8000), int(1.99 * 8000)
    assert all(np.abs(s[lo:hi]).max() == 0 for s in bed.stems.values())
    assert np.abs(bed.mix[int(4.0 * 8000) :]).max() > 0  # the ring-out


def test_bed_styles_and_keys_differ():
    base = generate_bed(120, "drop:1", rate=8000)
    lofi = generate_bed(120, "drop:1", style="lofi", rate=8000)
    major = generate_bed(120, "drop:1", scale="major", key="C", rate=8000)
    assert not np.array_equal(base.mix, lofi.mix) and not np.array_equal(base.mix, major.mix)
    assert major.grid["key"] == "C major"


@pytest.mark.parametrize(
    "kwargs",
    [{"bpm": 0}, {"style": "x"}, {"scale": "x"}, {"key": "H"}, {"fps": 0}, {"gaps": [99]}, {"sections": "intro:0"},
     {"sections": "nobars"}, {"sections": ""}],
)
def test_bed_errors(kwargs):
    args = {"bpm": 120, "sections": "intro:1", "rate": 8000, **kwargs}
    with pytest.raises(ValueError):
        generate_bed(**args)


def test_parse_sections():
    assert parse_sections("intro:2, drop:4") == [("intro", 2), ("drop", 4)]


def test_write_bed_files(tmp_path):
    bed = generate_bed(120, "intro:1,drop:1", rate=8000)
    paths = write_bed(bed, tmp_path / "bed")
    assert (tmp_path / "bed.wav").exists() and (tmp_path / "bed.grid.json").exists()
    for stem in ("drums", "bass", "pad", "arp"):
        assert (tmp_path / "bed.stems" / f"{stem}.wav").exists()
    with wave.open(paths["mix"]) as w:
        assert w.getnchannels() == 2 and w.getsampwidth() == 3 and w.getframerate() == 8000
    assert load_grid(paths["grid"])["bpm"] == 120
    again = write_bed(bed, tmp_path / "bed2")
    assert (tmp_path / "bed.wav").read_bytes() == (tmp_path / "bed2.wav").read_bytes()
    assert again["mix"].endswith("bed2.wav")


def test_detect_finds_the_tempo_of_a_bed():
    bed = generate_bed(128, "groove:8", rate=22050)
    r = detect(bed.mix, sr=22050)
    assert r["tempo"] == pytest.approx(128, abs=1.0)


# ---- cli ----------------------------------------------------------------------------------------


def test_cli_grid_and_align(tmp_path, capsys):
    gp = tmp_path / "g.json"
    assert cli_main(["grid", "--bpm", "120", "--duration", "5", "--json", str(gp)]) == 0
    cuts = tmp_path / "c.json"
    cuts.write_text(json.dumps({"cuts": [0.5, 1.0, 1.7]}))
    assert cli_main(["align", "--cuts", str(cuts), "--beats", str(gp)]) == 1
    assert "MISS" in capsys.readouterr().out
    cuts.write_text(json.dumps([0.5, 1.01]))
    assert cli_main(["align", "--cuts", str(cuts), "--beats", str(gp)]) == 0


def test_cli_detect_and_bed(tmp_path, capsys):
    wav = tmp_path / "c.wav"
    write_wav24(wav, click_track(110, seconds=16), SR)
    out = tmp_path / "d.json"
    assert cli_main(["detect", str(wav), "--json", str(out)]) == 0
    assert load_grid(out)["bpm"] == pytest.approx(110, abs=0.5)
    assert cli_main(["bed", "--bpm", "120", "--sections", "intro:1", "--out", str(tmp_path / "b")]) == 0
    assert cli_main(["bed", "--bpm", "120", "--sections", "oops", "--out", str(tmp_path / "b")]) == 2


def test_cli_detect_missing_librosa_message(tmp_path, capsys):
    pytest.importorskip("numpy")
    try:
        import librosa  # noqa: F401
    except ImportError:
        assert cli_main(["detect", str(tmp_path / "x.wav"), "--backend", "librosa"]) == 2
        assert "librosa" in capsys.readouterr().err


def test_librosa_backend_when_installed():
    pytest.importorskip("librosa")
    r = detect(click_track(120, seconds=20), sr=SR, backend="librosa")
    assert r["tempo"] == pytest.approx(120, abs=3) or r["tempo"] == pytest.approx(60, abs=2) or r["tempo"] == pytest.approx(240, abs=5)
    assert len(r["beats"]) > 10


# ---- half-time, drift, chance, hits and events --------------------------------------


def hits_at(times, levels, seconds, sr=SR, decay=0.012, seed=0):
    """A noise burst at each time, at its level."""
    rng = np.random.default_rng(seed)
    y = np.zeros(int(seconds * sr))
    n = int(0.08 * sr)
    for t, level in zip(times, levels):
        i = int(round(t * sr))
        burst = rng.standard_normal(n) * np.exp(-np.arange(n) / (decay * sr)) * level
        y[i : i + n] += burst[: len(y) - i]
    return y


def test_fit_tempo_reads_half_time_material_at_the_full_tempo():
    beat = 60.0 / 142.0
    times = [k * beat for k in range(int(39 / beat))]
    y = hits_at(times, [0.9 if k % 2 == 0 else 0.35 for k in range(len(times))], 40)
    env, hs = onset_envelope(y, SR)
    fit = fit_tempo(env, hs)
    assert fit["bpm"] == pytest.approx(142.0, abs=0.3)


def test_fit_tempo_keeps_a_slow_song_with_nothing_between_its_beats():
    env, hs = onset_envelope(click_track(70, 40, accent_every=0), SR)
    fit = fit_tempo(env, hs)
    assert fit["bpm"] == pytest.approx(70.0, abs=0.1)
    assert fit["doubled_from"] is None


def test_detect_returns_an_unbinned_tempo():
    r = detect(click_track(142.01, 40), sr=SR)
    assert r["tempo"] == pytest.approx(142.01, abs=0.05)


def test_drift_flags_a_tempo_change_and_passes_a_steady_track():
    steady = click_track(120, 60, accent_every=0)
    bent = np.concatenate([click_track(120, 30, accent_every=0), click_track(121, 30, accent_every=0)])
    spread = {}
    for name, y in (("steady", steady), ("bent", bent)):
        env, hs = onset_envelope(y, SR)
        fit = fit_tempo(env, hs, bpm_hint=120)
        spread[name] = drift(env, hs, fit["period"], fit["phase"])["spread_ms"]
    assert spread["steady"] < 5
    assert spread["bent"] > 20


BEAT = 0.6
GRID = [i * BEAT for i in range(400)]


def test_random_cuts_are_at_chance_and_on_beat_cuts_are_not():
    rng = np.random.default_rng(3)
    scattered = sorted(rng.uniform(1, 200, 50))
    assert not chance(scattered, GRID, 66, half=True).above_chance
    on_beat = [b * BEAT for b in sorted(rng.choice(np.arange(1, 300), 30, replace=False))]
    report = chance(on_beat, GRID, 17)
    assert report.above_chance and report.hits == 30


def bar_hits():
    """A hit on every beat: the first of each bar weighs most, the second and fourth little."""
    weights = (2.0, 0.3, 1.2, 0.3)
    return [{"t": i * BEAT, "w": weights[i % 4], "kinds": ["kick"]} for i in range(200)]


def test_plan_cuts_lands_on_strong_hits_and_varies():
    cuts = plan_cuts(bar_hits(), 0, 48, 0.8, 1.8, 3.6)
    assert len(cuts) > 10
    for c in cuts:
        assert round(c["t"] / BEAT) % 2 == 0
        assert c["t"] == pytest.approx(round(c["t"] / BEAT) * BEAT, abs=1 / 60)
    assert variety(cuts)[0] > 0.1
    assert cuts == plan_cuts(bar_hits(), 0, 48, 0.8, 1.8, 3.6)


def test_weigh_hits_merges_sources_and_favours_the_downbeat():
    hits = weigh_hits([("kick", 0.0, 1.0), ("bass", 0.02, 1.0), ("clap", 0.6, 1.0), ("hat", 0.75, 0.2)], 0.0, BEAT)
    assert [h["kinds"] for h in hits] == [["bass", "kick"], ["clap"], ["hat"]]
    assert hits[0]["w"] > hits[1]["w"] > hits[2]["w"]


def test_cli_align_fails_a_mechanical_cut_only_when_asked(tmp_path, capsys):
    grid = tmp_path / "grid.json"
    cuts = tmp_path / "cuts.json"
    cli_main(["grid", "--bpm", "100", "--duration", "60", "--json", str(grid)])
    cuts.write_text(json.dumps([4 * BEAT * i for i in range(1, 13)]), encoding="utf-8")
    assert cli_main(["align", "--cuts", str(cuts), "--beats", str(grid)]) == 0
    assert cli_main(["align", "--cuts", str(cuts), "--beats", str(grid), "--min-cv", "0.1"]) == 1
    assert "mechanical" in capsys.readouterr().out


def test_check_events_passes_hits_in_place_and_names_a_late_one():
    y = hits_at([1.0, 2.55], [0.8, 0.8], 6, decay=0.05)
    events = read_events([{"t": 1.0, "id": "a"}, {"t": 2.5, "id": "b"}, {"t": 4.0, "id": "c"}])
    a, b, c = check_events(y, SR, events)
    assert a.ok
    assert not b.ok and b.found_t == pytest.approx(2.55, abs=0.01)
    assert not c.ok and c.found_t == pytest.approx(2.55, abs=0.01)


def test_read_events_takes_cue_lists_at_their_peak():
    cues = {"cues": [{"start": 2.0, "sfx": "impact"}, {"start": 3.0}]}
    assert read_events(cues) == [{"start": 2.0, "sfx": "impact", "t": 1.95, "at": "peak", "id": "impact"}]


def test_the_librosa_backend_gives_the_process_its_own_cache(tmp_path):
    pytest.importorskip("librosa")
    code = ("import os, sys, numpy as np; from uppercut_beat_grid import detect; assert 'librosa' not in sys.modules; "
            "detect(np.random.default_rng(0).normal(0, 0.1, 22050 * 12), sr=22050, backend='librosa'); print(os.environ['NUMBA_CACHE_DIR'])")
    env = {k: v for k, v in os.environ.items() if k not in ("NUMBA_CACHE_DIR", "UPPERCUT_NUMBA_CACHE_OWNER")}
    env |= {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    used = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
    assert used.startswith(str(tmp_path))
    (store,) = (tmp_path / ".cache" / "uppercut-beat-grid").iterdir()
    assert [p.name.split("-")[0] for p in store.iterdir()] == ["done"]


def test_librosa_fit_backend_returns_the_true_tempo():
    pytest.importorskip("librosa")
    r = detect(click_track(142.01, 40), sr=SR, backend="librosa-fit")
    assert r["tempo"] == pytest.approx(142.01, abs=0.05)
    assert r["stable"]


def test_check_events_fails_a_cue_whose_peak_moved_three_frames():
    y = hits_at([1.0, 2.55], [0.8, 0.8], 6, decay=0.02)
    cues = read_events([{"t": 1.01, "id": "a", "file": "a.wav"}, {"t": 2.51, "id": "b", "file": "b.wav"}])
    a, b = check_events(y, SR, cues)
    assert a.at == "peak" and a.ok
    assert not b.ok and b.found_t == pytest.approx(2.56, abs=0.011)


# ---- tempo sections ------------------------------------------------------------------


def slowed(y, speed):
    """The same recording played at `speed`, pitch and all."""
    return np.interp(np.arange(int(len(y) / speed)) * speed, np.arange(len(y)), y)


@pytest.mark.parametrize("speed", [0.8, 0.84, 0.9])
def test_a_slowed_intro_gets_its_own_grid(speed):
    song = click_track(142.01, 60)
    intro = slowed(song[: 14 * SR], speed)
    r = detect(np.concatenate([intro, song]), sr=SR)
    first, second = r["sections"]
    assert first["bpm"] == pytest.approx(142.01 * speed, abs=0.15) and second["bpm"] == pytest.approx(142.01, abs=0.05)
    assert first["speed"] == pytest.approx(speed, abs=0.002) and second["speed"] == 1.0
    assert first["end"] == second["start"] == pytest.approx(14 / speed, abs=0.7)
    assert r["tempo"] == second["bpm"] and r["drift"]["spread_ms"] < 10
    gaps = np.diff([b for b in r["beats"] if b < 14 / speed - 1])
    assert gaps == pytest.approx(60 / (142.01 * speed), abs=0.002)


def test_a_slowed_outro_and_an_inserted_half_beat_are_found():
    song = click_track(120, 60, offset=0.0)
    r = detect(np.concatenate([song, slowed(song[: 16 * SR], 0.794)]), sr=SR)
    assert [s["speed"] for s in r["sections"]] == [1.0, pytest.approx(0.794, abs=0.002)]
    jumped = detect(np.concatenate([song[: 30 * SR], np.zeros(int(0.18 * SR)), song[30 * SR :]]), sr=SR)
    assert [round(s["bpm"]) for s in jumped["sections"]] == [120, 120]
    assert jumped["sections"][1]["start"] == pytest.approx(30, abs=0.7) and jumped["drift"]["spread_ms"] < 10


def test_a_steady_song_is_one_section_with_the_fitted_grid():
    r = detect(click_track(97.3, 80), sr=SR)
    assert len(r["sections"]) == 1 and r["sections"][0]["period"] == r["fit"]["period"]
    assert detect(np.concatenate([slowed(click_track(140, 14), 0.8), click_track(140, 50)]), sr=SR, sections=False)["sections"][0]["end"] > 60


def test_sections_leave_no_gap_and_bars_restart_with_each(tmp_path, capsys):
    song = click_track(142, 50, offset=0.0)
    y = np.concatenate([slowed(song[: 14 * SR], 0.8), song])
    env, hs = onset_envelope(y, SR)
    parts = tempo_sections(env, hs, fit_tempo(env, hs))
    assert parts[0]["start"] == 0 and all(a["end"] == b["start"] for a, b in zip(parts, parts[1:]))
    grid = grid_from_detection(detect(y, sr=SR))
    assert grid["sections"] and all(np.diff([b["t"] for b in grid["beats"]]) > 0.2)
    inside = [b for b in grid["beats"] if b["t"] > 20]
    assert all(b["beat"] == a["beat"] % 4 + 1 for a, b in zip(inside, inside[1:]))
    write_wav24(tmp_path / "a.wav", np.stack([y, y], 1), SR)
    assert cli_main(["detect", str(tmp_path / "a.wav")]) == 0
    assert "2 tempo sections" in capsys.readouterr().out


def test_the_block_by_block_estimate_equals_librosas():
    librosa = pytest.importorskip("librosa")
    from uppercut_beat_grid.detect import _onset_strength, _tempo_estimate

    y = click_track(133.4, 40).astype(np.float32)
    whole = librosa.onset.onset_strength(y=y, sr=SR, hop_length=64, aggregate=np.median)
    blocks = _onset_strength(librosa, y, SR, 64)
    assert np.abs(whole - blocks).max() < 1e-3 * whole.max()
    assert _tempo_estimate(librosa, blocks, SR, 64) == pytest.approx(
        float(np.atleast_1d(librosa.feature.tempo(onset_envelope=whole, sr=SR, hop_length=64))[0]))
