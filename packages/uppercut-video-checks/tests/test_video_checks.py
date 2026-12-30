"""Every check passes one good clip and fails its planted fault. The clip is a camera panning over three detailed pictures."""

import shutil
import subprocess

import numpy as np
import pytest

import uppercut_video_checks as vc

FPS, H, W = 30, 108, 192
CUTS = (45, 90)
RATE = 8000


def picture(seed):
    rng = np.random.default_rng(seed)
    big = np.kron(rng.random((40, 60)), np.ones((8, 8)))
    kernel = np.ones(5) / 5
    for axis in (0, 1):
        big = np.apply_along_axis(np.convolve, axis, big, kernel, "same")
    return np.clip(big * 0.8 + 0.1, 0, 1)


PICTURES = [picture(s) for s in (1, 2, 3)]


def good(count=150):
    out = []
    for n in range(count):
        shot = sum(n >= c for c in CUTS)
        x = 10 + n
        y = PICTURES[shot][20:20 + H, x:x + W]
        out.append(np.stack([y, np.full((H, W), 0.4 + 0.1 * shot), np.full((H, W), 0.6 - 0.1 * shot)]).astype(np.float32))
    return out


def series(frames):
    return vc.FrameSeries(frames, FPS)


def every_fault(frames):
    s = series(frames)
    cuts = s.cuts()
    return {name: [f.time for f in found] for name, found in {
        "blank": vc.blank_stretches(s), "first": vc.odd_first_frames(s, cuts), "spike": vc.one_frame_spikes(s, cuts),
        "stutter": vc.stutter(s, cuts)}.items() if found}


def test_the_good_clip_has_its_cuts_and_no_fault():
    assert series(good()).cuts() == list(CUTS)
    assert every_fault(good()) == {}


def swing(burst=()):
    """Two shots by a camera that swings, joined at frame 22. burst: one shot, covered on these frames by something else on each."""
    for n in range(45):
        x = 10 + 3 * n
        y = PICTURES[n >= 22 and not burst][20:20 + H, x:x + W]
        if n in burst:
            k = burst.index(n)
            y = 0.2 * y + 0.8 * PICTURES[2][60 * k:60 * k + H, 70 * k:70 * k + W]
        yield np.stack([y, np.full((H, W), 0.5), np.full((H, W), 0.5)]).astype(np.float32)


def test_a_cut_between_two_fast_shots_is_found_and_a_burst_is_none():
    assert series(swing()).cuts() == [22]
    assert series(swing(burst=(22, 23, 24))).cuts() == []


def test_a_title_over_a_fast_shot_is_no_cut():
    frames = list(swing(burst=(99,)))
    rng = np.random.default_rng(4)
    title = np.kron(rng.integers(0, 2, (8, 20)), np.ones((6, 6)))
    for f in frames[22:]:
        f[0, 20:68, 30:150] = title
    assert series(frames).cuts() == []


def test_blank_under_grain_is_found_and_grain_over_a_picture_is_not():
    rng, frames = np.random.default_rng(9), good()
    for f in frames:
        f[0] += rng.normal(0, 0.012, (H, W))
    assert every_fault(frames) == {}
    for n in range(60, 135):
        frames[n][0] = 0.2 + rng.normal(0, 0.012, (H, W))
    assert every_fault(frames) == {"blank": [2.0]}
    assert vc.blank_stretches(series(frames), planned=[(2.0, 4.5)]) == []


def test_an_ungraded_first_frame_is_found():
    frames = good()
    frames[45][0] = np.clip(frames[45][0] * 0.7 + 0.25, 0, 1)
    frames[45][1:] = 0.5
    assert every_fault(frames) == {"first": [1.5]}
    assert vc.odd_first_frames(series(frames), [45], events=[1.5]) == []


@pytest.mark.parametrize("box", [(0, H, 0, W), (40, 52, 90, 102)])
def test_one_white_frame_or_disc_is_found(box):
    frames = good()
    frames[70][0, box[0]:box[1], box[2]:box[3]] = 1.0
    assert every_fault(frames) == {"spike": [round(70 / FPS, 3)]}
    assert vc.one_frame_spikes(series(frames), [], planned=[(2.0, 2.5)]) == []


def spikes(frames):
    s = series(frames)
    return [f.time for f in vc.one_frame_spikes(s, s.cuts())]


def with_mover(frames, places, size=12, level=1.0):
    """A small bright square, sharp as with a short shutter, at one (row, column) a frame."""
    out = [f.copy() for f in frames]
    for f, place in zip(out, places):
        if place:
            y, x = place
            f[0, y:y + size, x:x + size] = level
    return out


ACROSS = [(30, 6 + 14 * abs((n + 11) % 22 - 11)) for n in range(150)]   # 14 px a frame, back and forth


def test_a_small_fast_mover_is_not_a_fault_and_a_disc_beside_it_is():
    frames = with_mover(good(), ACROSS)
    assert spikes(frames) == []
    frames[70][0, 80:92, 40:52] = 1.0
    assert spikes(frames) == [round(70 / FPS, 3)]


def test_a_jump_from_rest_to_rest_is_not_a_fault_and_a_blink_is():
    still = [np.stack([PICTURES[0][:H, :W] * 0.6] * 3).astype(np.float32) for _ in range(60)]
    jump = with_mover(still, [(40, 60)] * 30 + [(40, 85)] + [(40, 110)] * 29)
    assert spikes(jump) == []
    caption = [f.copy() for f in still]
    for n, f in enumerate(caption):
        if n != 30:
            f[0, 90:98, 20:(150 if n < 30 else 156)] = 0.02
    assert spikes(caption) == [1.0]


def test_a_panel_that_is_blank_between_two_screens_is_found():
    """The clip of the next screen was not ready: a dark interface, so the fault is faint and its neighbours differ."""
    frames = []
    for n in range(60):
        f = np.full((3, H, W), 0.03, np.float32)
        f[0, :, :50] += PICTURES[2][:H, :50] * 0.2
        if n != 30:
            f[0, 10:90, 60:180] += PICTURES[n > 30][:80, :120] * 0.12
        frames.append(f)
    assert spikes(frames) == [1.0]


def test_a_large_blank_is_found_in_a_moving_shot_and_on_the_last_frame_of_it():
    for n in (70, 44):   # the cut is at 45
        frames = good()
        frames[n][0, 18:90, 30:162] = 0.0
        assert spikes(frames) == [round(n / FPS, 3)]


def test_a_frame_of_another_shot_is_found():
    frames = good()
    frames[70] = good()[110]
    assert spikes(frames) == [round(70 / FPS, 3)]


def test_a_burst_on_the_second_frame_is_not_a_missing_grade():
    frames = good()
    for n in range(46, 60):
        frames[n][0, :40, :90] = 1.0
    s = series(frames)
    assert vc.odd_first_frames(s, [45]) == []


def test_a_throttled_recording_stutters_and_half_rate_footage_does_not():
    whole = [np.stack([PICTURES[0][20:20 + H, 10 + n:10 + n + W]] * 3).astype(np.float32) for n in range(150)]
    assert "pictures a second" in vc.stutter(series([whole[n // 6 * 6] for n in range(150)]), [])[0].text
    assert every_fault([whole[n // 2 * 2] for n in range(150)]) == {}


def test_one_repeated_frame_is_found():
    frames = good()
    frames[70] = frames[69].copy()
    assert every_fault(frames) == {"stutter": [round(70 / FPS, 3)]}


def test_one_repeated_frame_is_found_while_the_camera_changes_speed():
    x = np.cumsum([3 + 1.2 * np.sin(n / 2) for n in range(60)]).round().astype(int)
    frames = [np.stack([PICTURES[0][20:20 + H, 5 + k:5 + k + W]] * 3).astype(np.float32) for k in x]
    assert vc.stutter(series(frames), []) == []
    frames[33] = frames[32].copy()
    assert [f.time for f in vc.stutter(series(frames), [])] == [1.1]


def test_a_planned_flash_is_present_late_or_missing():
    frames = good()
    frames[71][0] = 1.0
    s = series(frames)
    assert vc.missing_event(s, 71 / FPS, returns=True) is None
    assert "1 late" in vc.missing_event(s, 70 / FPS, returns=True).text
    assert "not in the file" in vc.missing_event(s, 20 / FPS, returns=True).text


def test_a_seam_that_skips_source_frames():
    whole = [PICTURES[0][20:20 + H, 10 + n:10 + n + W].astype(np.float32) for n in range(120)]
    assert vc.broken_seam(series(whole), 2.0) is None
    assert "missing" in vc.broken_seam(series(whole[:60] + whole[63:]), 2.0).text


def test_hot_pixels_boil_and_highlights_do_not():
    rng, a = np.random.default_rng(4), np.full((90, 160), 40, np.uint8)
    b, spots = a.copy(), rng.choice(29 * 52, 40, replace=False)
    a[spots // 52 * 3 + 2, spots % 52 * 3 + 2] = 240
    assert vc.hot_pixels(a, b) == 40
    assert vc.hot_pixels(a, a) == 0
    b[30:50, 30:50] = 240
    assert vc.hot_pixels(b, np.full_like(b, 40)) == 0


def test_grain_does_not_hide_a_held_picture():
    rng = np.random.default_rng(5)
    held = [np.clip(PICTURES[0][:H, :W] + rng.normal(0, 0.01, (H, W)), 0, 1).astype(np.float32) for _ in range(90)]
    assert (series(held).active[1:] < 0.12).mean() > 0.95
    assert (series(good()).active[1:] < 0.12).mean() < 0.05


def shot(offsets):
    big = (np.kron(np.random.default_rng(6).random((60, 90)), np.ones((6, 6))) * 200 + 20)
    big = sum(np.roll(big, k, 1) for k in range(4)) / 4
    return [big[20:276, 40 + x:40 + x + 384].astype(np.uint8) for x in offsets]


def test_jitter_on_a_still_and_on_a_moving_camera():
    alternate = [n % 2 for n in range(25)]
    assert vc.shake(shot([0] * 25)).pixels == 0
    assert vc.shake(shot(alternate)).visible()
    pan = [2 * n for n in range(25)]
    assert not vc.shake(shot(pan)).visible()
    assert vc.shake(shot([a + b for a, b in zip(pan, alternate)])).visible()
    assert not vc.shake(shot([n // 2 * 4 for n in range(25)])).visible()          # every picture shown twice
    assert not vc.shake(shot([round(9 * np.sin(n / 5)) + 20 for n in range(25)])).pixels > 0.5


def stage(dancer, shake=(0,) * 25, dark=False):
    """A detailed stage with a textured dancer who moves on her own, and the whole picture shifted by `shake`."""
    big = np.kron(np.random.default_rng(6).random((140, 240)), np.ones((6, 6))) * (160 if not dark else 0) + 20
    big = sum(np.roll(big, k, 1) for k in range(4)) / 4
    body = np.kron(np.random.default_rng(7).random((40, 25)), np.ones((8, 8))) * 200 + 30
    out = []
    for d, s in zip(dancer, shake):
        f = big.copy()
        f[200:520, 500 + d:700 + d] = body
        out.append(f[60:780, 40 + s:1320 + s].astype(np.uint8))
    return out


def test_a_dancer_who_alternates_is_not_jitter_and_a_picture_that_shakes_behind_her_is():
    alternate = [n % 2 for n in range(25)]
    dancer = [3 * a for a in alternate]
    assert not vc.shake(stage(dancer)).visible()
    assert not vc.shake(stage(dancer, dark=True)[:8]).visible()                    # too few frames to tell
    shaken = vc.shake(stage(dancer, alternate))
    assert shaken.visible() and shaken.pixels == pytest.approx(1, abs=0.1)
    runs = np.random.default_rng(3).integers(-30, 30, 25)
    assert not vc.shake(stage(runs)).visible()
    assert vc.shake(stage(runs, alternate)).visible()


WORDS = [(0.4 + k * 0.8, 0.8 + k * 0.8, f"word{k}") for k in range(12)]


def voice(words=WORDS, seconds=11.0):
    t = np.arange(int(seconds * RATE)) / RATE
    y = np.random.default_rng(7).normal(0, 0.0005, len(t))
    for k, (a, b, _) in enumerate(words):
        on = (t >= a) & (t < b)
        y[on] += 0.4 * np.sin(2 * np.pi * (150 + 7 * k) * t[on] + 3 * np.sin(2 * np.pi * (2 + k % 5) * t[on]))
    return y.astype(np.float32)


def test_sound_faults():
    y = voice()
    assert vc.clicks(y, RATE) == []
    popped = y.copy()
    popped[30000] = 1.0
    assert vc.clicks(popped, RATE) == [pytest.approx(3.75, abs=0.01)]
    assert vc.missing_voice(y, RATE, WORDS) == []
    assert "voice is silent" in vc.missing_voice(y * 1e-4, RATE, WORDS)[0].text
    talk = [(0.4 * k, 0.4 * k + 0.4, "la") for k in range(20)]
    gone = voice(talk)
    gone[2 * RATE:4 * RATE] = 0
    assert [round(f.time, 1) for f in vc.missing_voice(gone, RATE, talk)] == [2.0]


def test_a_middle_that_slipped_is_found_by_correlation():
    mix = voice()
    assert vc.mix_faults(vc.mix_offsets(mix, mix, RATE)) == []
    gap = RATE // 10
    slipped = np.concatenate([mix[:3 * RATE], mix[3 * RATE - gap:8 * RATE], mix[8 * RATE + gap:]])
    assert len(slipped) == len(mix)
    found = vc.mix_faults(vc.mix_offsets(slipped, mix, RATE, length=2.0))
    assert found and all("100 ms late" in f.text for f in found)
    other = voice([(a + 0.21, b + 0.3, w) for a, b, w in WORDS[::2]])
    assert any("not the mix" in f.text for f in vc.mix_faults(vc.mix_offsets(other, mix, RATE)))


def test_a_change_in_the_sound():
    y = voice()
    assert vc.sound_changes(y, y + np.random.default_rng(8).normal(0, 0.002, len(y)), RATE) == []
    quiet = y.copy()
    quiet[4 * RATE:5 * RATE] *= 0.4
    (start, end), *rest = vc.sound_changes(y, quiet, RATE)
    assert not rest and 3.9 <= start < end <= 5.1


def test_captions_early_late_and_drifting():
    onsets = [a for a, _, _ in WORDS]
    heard = [(a - 0.25, b, w) for a, b, w in WORDS]                                # what a recogniser stamps after a pause
    at = lambda lines, words=(): vc.caption_faults(lines, vc.caption_timing(lines, onsets, words))
    assert at(WORDS) == [] and at(WORDS, heard) == []
    for shift, says in ((-0.3, "before"), (0.3, "after")):
        lines = [(a + shift, b + shift, w) for a, b, w in WORDS]
        assert says in at(lines, heard)[0].text
        assert at(vc.retime(lines, vc.caption_timing(lines, onsets, heard)), heard) == []
    copied = [(a - 0.25, b, w) for a, b, w in WORDS]
    assert at(copied, heard), "captions that agree with the transcript can still be early"
    slow = [(a + 0.022 * k, b + 0.022 * k, w) for k, (a, b, w) in enumerate(WORDS)]
    assert any("last third" in f.text for f in at(slow, heard))
    assert "none of the" in at([(30, 31, "elsewhere")], heard)[0].text


def test_words_against_their_planned_times():
    plan = [(0.4 * k + (k // 6), 0.4 * k + (k // 6) + 0.35, f"w{k}") for k in range(36)]
    stamped = [(a - 0.25 if k % 6 == 0 else a + 0.03, b, w) for k, (a, b, w) in enumerate(plan)]
    assert vc.word_time_faults(vc.word_offsets(plan, stamped)) == []
    assert "+0.5" in vc.word_time_faults(vc.word_offsets(plan, [(a + 0.5, b, w) for a, b, w in plan]))[0].text
    drifting = [(a + 0.004 * k, b, w) for k, (a, b, w) in enumerate(plan)]
    assert "last third" in vc.word_time_faults(vc.word_offsets(plan, drifting))[0].text
    assert "no expected word" in vc.word_time_faults(vc.word_offsets(plan, [(0, 1, "other")]))[0].text


def test_speech_onsets_need_a_pause():
    flags = np.zeros(500, bool)
    flags[40:100] = flags[105:160] = flags[200:260] = True                          # the 0.05 s gap is inside a phrase
    assert vc.speech_onsets(flags, 0.01) == [0.4, 2.0]


ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH")


def write(path, chain):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r={FPS}:d=2", "-vf",
                    f"{chain},format=yuv420p", "-c:v", "libx264", "-crf", "16", str(path)], check=True)
    return str(path)


@ffmpeg
def test_files_are_decoded_and_compared_outside_the_allowed_range(tmp_path):
    old = write(tmp_path / "old.mp4", "null")
    new = write(tmp_path / "new.mp4", "drawbox=x=60:y=60:w=90:h=60:c=white:t=fill:enable='between(n,30,39)'")
    assert (vc.probe(old).width, vc.probe(old).fps) == (640, FPS)
    assert vc.FrameSeries.read(old).count == 60
    assert len(list(vc.gray_frames(old, 640, 360, start=1.0, count=5))) == 5
    assert vc.changes_outside(list(vc.frame_changes(old, old)), FPS) == []
    changes = list(vc.frame_changes(old, new))
    assert vc.changes_outside(changes, FPS, [(1.0, 40 / FPS)]) == []
    assert "10 frames differ between 1.00 and 1.33s" in vc.changes_outside(changes, FPS)[0].text
    with pytest.raises(vc.DecodeError):
        vc.probe(str(tmp_path / "missing.mp4"))


@ffmpeg
def test_pictures_and_windows_from_one_pass_are_the_frames_a_seek_finds(tmp_path):
    clip = write(tmp_path / "clip.mp4", "null")
    shown = vc.frame_times(clip)
    assert len(shown) == 60 and shown[0] == 0 and shown[-1] == pytest.approx(59 / FPS, abs=1e-3)
    wanted = [1.5, 0.0, 0.41, 0.41, 9.0]
    pictures = vc.pictures_at(clip, wanted, 160)
    for t, picture in zip([1.5, 0.0, 0.41, 0.41, 59 / FPS - 0.001], pictures):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", clip, "-frames:v", "1", "-vf", "scale=160:-2", "-f",
                              "image2pipe", "-c:v", "ppm", "-"], capture_output=True, check=True).stdout
        assert np.array_equal(picture, np.frombuffer(raw, np.uint8)[-picture.size:].reshape(picture.shape))
    many = vc.pictures_at(clip, [n / FPS for n in range(60)] * 3, 32)              # more terms than one ffmpeg sum may hold
    assert len(many) == 180
    info = vc.probe(clip)
    for (start, count), frames in zip([(0.2, 5), (1.0, 7)], vc.gray_windows(clip, info, [(0.2, 5), (1.0, 7)])):
        assert all(np.array_equal(a, b) for a, b in zip(list(frames), vc.gray_frames(clip, 640, 360, start=start, count=count), strict=True))


@ffmpeg
def test_only_the_shaking_stretch_of_a_file_is_jitter(tmp_path):
    shaking = write(tmp_path / "shaking.mp4", "format=yuv444p,pad=644:360:2:0,crop=640:360:'2+gte(n,30)*mod(n,2)':0")
    assert [s.visible() for s in vc.shakes(shaking, [(0.1, 24), (1.1, 24)])] == [False, True]
    assert vc.shakes(shaking, []) == []


def test_a_still_matches_its_frame_whatever_its_level():
    a = PICTURES[0][:36, :64]
    assert vc.picture_gap(a, a * 0.98 + 0.05) < 0.01
    assert vc.picture_gap(a, PICTURES[1][:36, :64]) > 0.3
