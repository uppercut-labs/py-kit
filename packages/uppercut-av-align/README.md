# uppercut-av-align

Two measurements an edit of recorded speech depends on. It lines up two recordings of the same event by their sound, a camera and a separate microphone for example, including the drift between their clocks and the stretches one of them does not cover. And it finds where speech starts and stops by pitch, so breaths and room noise count as pauses.

## Install

```sh
pip install uppercut-av-align
```

Requires Python 3.10 or newer and numpy. Reading media files needs `ffmpeg` and `ffprobe` on your PATH; the functions that take samples work without them.

## Example

```python
from uppercut_av_align import Speech, align_files, write_synced

found = align_files("camera.mov", "microphone.wav")
print(found.kind, found.offset, found.ppm)      # one offset 2.35 0.0
print(found.recording_only)                     # ((21.65, 24.0),): sound with no picture
write_synced("camera.mov", "microphone.wav", found, "synced.mov")

speech = Speech.load("synced.mov")
print(speech.runs(0, 10))                       # [(0.4, 1.0), (2.0, 2.5)]
print(speech.pause_at(1.4))                     # (1.0, 2.0)
```

From the command line:

```sh
uppercut-av-align camera.mov microphone.wav --out synced.mov --json align.json
uppercut-speech-edges synced.mov
uppercut-speech-edges synced.mov 12.0-13.5
```

`uppercut-av-align` exits with status 1 when the recordings do not sound alike or their clocks jump. `uppercut-speech-edges` prints each stretch of speech, or draws every 10 ms frame of the ranges you give it.

## Lining up two recordings

Two recorders run on two clocks, so an offset measured in one place can be wrong a minute later. The recordings are compared in up to 12 windows from start to end, in the voice band, and described as one of three kinds:

| `kind` | Meaning |
| --- | --- |
| `one offset` | Every window agrees within half a frame at 60 fps (1/120 s). |
| `steady drift` | A straight line fits within the same tolerance. `rate` and `ppm` hold the drift. |
| `uneven` | The clocks jump. `jump` gives the two windows on either side of the largest change. |

`reference time = recording time * rate + offset`. On synthetic pairs a 2.350 s shift comes back within 2 ms and a 1000 ppm drift within 40 ppm.

| Name | What it does |
| --- | --- |
| `align_files(reference, recording, *, reference_stream=0, recording_stream=0)` | Aligns two media files. Coverage is reported against the picture's length. |
| `align(reference, recording, *, reference_seconds=None)` | The same for two arrays of mono 8 kHz samples. |
| `Alignment` | `kind`, `offset`, `rate`, `ppm`, `spread`, `residual`, `windows`, `recording_only`, `reference_only`, `jump` and `to_dict()`. |
| `write_synced(reference, recording, alignment, out, *, recording_stream=0)` | Copies the picture without re-encoding and puts the shifted, rate-corrected recording under it. |
| `best_match(template, search)` | Index and score of normalised cross-correlation, for your own windows. |
| `fit_windows(windows, tolerance=HALF_FRAME)` | Turns measured windows into an `Alignment`. |

## Speech edges

A 10 ms frame is speech when it has a pitch between 70 and 300 Hz and is louder than -40 dBFS, or when it is a burst louder than -38 dBFS within 150 ms of such a frame. A level threshold on its own counts breaths as speech and leaves up to two seconds of them in a cut.

| Name | What it does |
| --- | --- |
| `Speech(samples)`, `Speech.load(path)` | Measures mono 16 kHz samples, or a media file. `speech`, `pitched`, `pitch` and `db` hold one value per 10 ms. |
| `.first(start, end)`, `.last(start, end)` | The first onset and the last offset in a range, or None when it is silent. |
| `.pause_at(t)` | Start and end of the pause that holds `t`, or None in speech. |
| `.runs(start, end, min_pause=0.15)` | Stretches of speech. Pauses shorter than `min_pause`, such as the stop inside a word, are bridged. |
| `.fit_words(words)` | Moves speech-recognition word times (`{"s": start, "e": end, "w": text, ...}`) onto the voice, in place, and returns the words that moved with their old times. A word stamped wholly inside the pause before its sound starts at the onset and shares the sound with the words after it, by length of text. |
| `REACH` | 0.35 s, how early a recogniser stamps a word after a pause. A word further than this from any sound keeps its times. |
| `describe(speech, start, end)` | Text rows that draw each frame: voiced, unvoiced, breath or silence, with level and pitch. |
| `decode_speech(path)`, `decode_mono(path, rate, *, stream=0, filters="")` | Samples from any media file. Audio that starts later than the picture is padded, so times match the picture. |
| `media_seconds(path)` | Length of the picture, or of the file when it has none. |

## Errors

- `ValueError` when two recordings do not sound alike, overlap too little, a file has no sound to align or no such stream, or `write_synced` is given an uneven alignment.
- `RuntimeError` when ffmpeg is missing or cannot read or write a file.

## License

MIT
