# uppercut-media-check

Decodes a finished video or audio file once and checks it: is it whole, is it what you asked for, and is any of it black, still or silent for too long. A file that could not be measured never passes.

It exists because the usual check says yes too often. `ffmpeg -v error -i film.mp4 -f null -` exits with 0 on an MP4 that was cut in half, and `ffprobe` still gives the full length and frame count. With `-xerror` that MP4 is caught, but a WebM cut in half and an MP4 with damaged data in the middle still exit with 0. This package counts every line that ffmpeg logs as an error, and compares what came out with what the file says about itself.

Use it on any finished file. For faults that only show between frames, such as jitter, stutter, a single white frame, or captions that drift from their words, use [uppercut-video-checks](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-video-checks): it works on a render whose cuts and captions you know, and does not look for damage or wrong facts.

## Install

```sh
pip install uppercut-media-check
```

macOS, Linux and Windows, Python 3.10 or later, and ffmpeg 5.1 or later with `ffprobe` on `PATH`. It installs [uppercut-ffmpeg-loudness](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-ffmpeg-loudness), which reads the loudness.

## Use

```console
$ media-check final.mp4 --size 1280x720 --fps 30 --duration 10 --color bt709 --audio required --faststart
final.mp4: h264 1280x720 30 fps yuv420p; aac 48000 Hz 2 ch; 300 frames, 10.00 s; -15.1 LUFS, -0.7 dBTP
  passed
$ media-check copied.mp4
copied.mp4: h264 1280x720 30 fps yuv420p; aac 48000 Hz 2 ch
  problem  decode: it is damaged or cut off after 4.90 s: ffmpeg says Invalid NAL unit size (2768 > 1913).; [...]
  FAILED
```

From Python:

```python
from uppercut_media_check import Expected, Span, check

report = check("final.mp4", Expected(size=(1280, 720), loudness_lufs=-14, allow_still=(Span(8, 10),)))
print(report.passed)
for problem in report.problems:
    print(problem.check, problem.message)
```

```text
False
loudness the loudness is -15.1 LUFS, not -14
```

`probe(path)` gives only the facts, without decoding. `measure(media)` gives the measurements without a verdict, and `judge(media, measurement, expected)` the verdict on them.

## What is always checked

| Check | Limit | Change it with |
| --- | --- | --- |
| Damaged or cut off | none | |
| Black picture | 0.5 s | `--max-black`, `--allow-black 0:1.5,28:` |
| Picture that stands still | 5 s | `--max-still`, `--allow-still` |
| Silence, below -50 dB | 5 s | `--max-silence`, `--allow-silence`, `--silence-db` |
| Sound and picture ending apart | 0.1 s | `--max-end-gap` |

A limit can be `off`. A file that is black, still or silent from start to end is a problem however short it is.

## What is checked when you ask

| Option | What it wants |
| --- | --- |
| `--size WxH` | The size as shown, after the rotation that phones store |
| `--fps RATE` | `60`, `59.94` or `60000/1001`, and frames at an even pace |
| `--frames N` | The number of frames that decode, not the number the file states |
| `--duration SECONDS`, `--tolerance SECONDS` | The length of the picture, within 0.05 s |
| `--video-codec`, `--pix-fmt` | Names as ffprobe gives them |
| `--color NAME` | All three color tags, such as `bt709` |
| `--audio required` or `none` | A sound stream, or no sound stream |
| `--audio-codec`, `--sample-rate`, `--channels` | Facts of the sound |
| `--faststart` | The index of an MP4 or MOV at the front, so it plays while it loads |
| `--loudness LUFS`, `--loudness-tolerance LU` | Integrated loudness, within 1 LU |
| `--true-peak DBTP` | No true peak above this |

`--json PATH` writes all facts and measurements to a `.json` file, `-` for standard output. `--timeout SECONDS` gives up on a file.

Warnings never fail a file. They name what goes wrong later, in an edit: a frame rate that varies, missing color tags, a stored rotation, odd sizes, and more than one sound stream.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every file passed |
| 1 | A file has a problem |
| 2 | A file could not be measured, ffmpeg is missing, the command is wrong, or the `--json` file could not be written |

## Rules it keeps

- Black means that 99.8% of the pixels are at luma 24 or lower. A dark page with a little text on it is not black.
- Still means that no block of 8 x 8 pixels changed. A small moving thing counts as movement, and the noise of an encoder does not.
- The filters that look for black and silence get a known black frame and a known silence after the end of the file. If those are not found, nothing was measured, and the result is code 2.
- Cover art in a sound file is not a picture.

## Limits

- Ogg, MPEG-TS and raw AAC files do not say how long they should be. One that was cut exactly between two packets looks whole, so give `--duration` or `--frames`.
- A WAV that was written into a pipe, as many speech services send it, says that it goes on forever, and so it fails as cut off. `ffmpeg -i in.wav -c copy out.wav` gives it its length.
- Only the first picture and the first sound stream are measured.
- Clicks and pops are not looked for.
- On four busy cores, a minute of 1080p at 60 frames a second took about 30 seconds of processor time.

## License

MIT
