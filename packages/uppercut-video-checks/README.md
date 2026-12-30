# uppercut-video-checks

Finds the faults of a rendered video that show between frames, and between the picture, the sound and the captions. Black, freeze and loudness detection pass all of these:

- a picture that shakes by a fraction of a pixel on every other frame
- a recording that changes five times a second inside a 60 fps file, or one frame shown twice in a steady move
- one white frame, or a stray disc on a single frame
- the first frame of a shot without its colour grade
- seconds of empty background under moving film grain
- sound whose middle slipped by 100 ms while both streams keep their length
- captions that arrive before their word, or drift through a long piece
- a repair that also changed a shot nobody asked to change

The checks are functions over numpy arrays. A few helpers decode files with ffmpeg.

To check any finished file for damage, wrong size, rate or length, long black, still or silent stretches and loudness, use [uppercut-media-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-media-check).

```sh
pip install uppercut-video-checks
```

Requires Python 3.10 or newer and numpy. `ffmpeg` and `ffprobe` are needed only to read files; name them with `ffmpeg=` and `ffprobe=` when they are not on PATH.

```python
import uppercut_video_checks as vc

series = vc.FrameSeries.read("render.mp4")
cuts = series.cuts()
for fault in vc.one_frame_spikes(series, cuts) + vc.odd_first_frames(series, cuts) + vc.stutter(series, cuts):
    print(f"{fault.time:.2f}s {fault.text}")

for time, shake in zip([4.0, 9.5], vc.shakes("render.mp4", [(4.0, 25), (9.5, 25)])):
    print(time, shake.pixels, shake.visible())
```

Every check returns `Fault(time, text)` tuples, in seconds from the start. A list that comes back empty means the check ran and found nothing.

## Picture

`FrameSeries(frames, fps)` makes one pass over float32 planes, 0-1, about 192 px wide, and keeps three frames in memory. `FrameSeries.read(path)` decodes a file into it.

| Function | Finds |
| --- | --- |
| `series.cuts(threshold=0.12)` | Frames that start a shot |
| `blank_stretches(series)` | 2 s or more with nothing outside the caption band |
| `odd_first_frames(series, cuts)` | A first frame with another colour than the second, on the same picture |
| `one_frame_spikes(series, cuts)` | A frame that holds something neither neighbour has: a flash, a stray disc, a blank panel, a frame of another shot |
| `stutter(series, cuts)` | Movement under a third of the frame rate at a steady step, and single repeated frames |
| `missing_event(series, time, returns=False)` | A planned flash, insert or punch-in that is absent, early or late |
| `broken_seam(series, time)` | A join meant to be invisible that skips or repeats source frames |
| `hot_pixels(frame, following)` | The number of lone bright pixels that are gone one frame later |
| `shake(frames)` | Every-other-frame jitter in pixels, over about 24 full-size luma frames of one shot |
| `shakes(path, windows)` | The same for many `(start, frames)` windows of a file, read in one pass |

### Fast motion

Something small that moves fast is at each place for one frame only, as a stray disc is. `one_frame_spikes` calls it movement when it pops on the frames either side as well, when both neighbours have it a little further along, when it goes from rest to rest, or when its surroundings change with it. In 16,000 frames of four finished videos with fast game footage, screen recordings, interface captures and a presenter it reported nine: a white flash, a caption that blinked, and seven panels that were blank for one frame.

It has limits. A bright disc a sixteenth of the picture wide, planted at random places in the two game videos, was found 81 and 91 times in 100; it is missed where honest one-frame flashes just as strong surround it, and in the fastest fight scenes that is about half the time. On calm footage it is found nearly every time. Games also draw sparks and flickers that last exactly one frame, and at 60 fps those are reported. A small shape that touches the border counts as something that enters the picture, and on the first and last frame of a shot only a flash or a blank is found.

A shake that is much smaller than what the camera does in the same frames is missed too.

`planned=[(start, end)]` and `events=[time]` name what is there on purpose. `series.active` is the share of the picture that moves in each frame, with film grain left out.

## Sound and captions

| Function | Finds |
| --- | --- |
| `clicks(samples, rate)` | Times of clicks at bad joins |
| `missing_voice(samples, rate, words)` | Spoken time without sound |
| `mix_offsets(audio, mix, rate)`, `mix_faults(offsets)` | How late the file plays its mix, in five windows; over 40 ms is a fault |
| `sound_changes(old, new, rate)` | Stretches where two soundtracks differ |
| `caption_timing(lines, onsets, words)`, `caption_faults(lines, timings)` | Lines that show over 0.05 s before or 0.15 s after their first word, and drift by thirds |
| `retime(lines, timings)` | The same captions, moved onto their words |
| `word_offsets(expected, heard)`, `word_time_faults(offsets)` | Words that run away from their planned times |

Speech recognisers stamp the first word after a pause 0.2 to 0.3 s early, so captions copied from a transcript agree with it and still arrive early. `caption_timing` takes the onsets measured in the sound (`speech_onsets(flags, hop)` turns speech flags into onsets) and uses the transcript only to tell which word a line starts with.

## Frames of a file

`pictures_at(path, times, width)` returns the frame on screen at each time as RGB arrays, for contact sheets. Frames that lie close together come from one decode. A seek for each one decodes the same stretch again and again: on a three-minute 4K file that took twenty times as long.

## Two versions

```python
changes = list(vc.frame_changes("kept.mp4", "repaired.mp4"))
for fault in vc.changes_outside(changes, 60, allowed=[(12.0, 15.5)]):
    print(fault.text)   # shot 4 (18.00-21.50s): 210 frames differ between ..., luma 0.42 -> 0.21
```

`frame_changes` subtracts the files at full size and averages the difference into 64 blocks across. A block over 12/255 or a frame over 4/255 is a change; a second encode of the same picture stays under both. `picture_gap(a, b)` compares a still with the frame it previews.

## Where the thresholds come from

A master that kept one sub-frame of its motion blur per frame measured up to 0.98 px of jitter and its owner saw it at once; the corrected one measured 0.016 px. The limit is 0.1 px. One renderer shipped 138 of 143 cuts with an ungraded first frame. A shake counts when a third of the picture shares it: in 176 honest windows of two music videos filmed inside games, no shared step of 0.1 px or more passed the rule, and the same windows shaken by half a pixel were found in all but a few. The tests hold one good clip and one planted fault for every check.

## License

MIT
