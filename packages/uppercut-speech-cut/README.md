# uppercut-speech-cut

Cuts pauses, filler words, mistakes that were said again, and marked parts out of a talk, and keeps picture, sound, captions and chapters together. It also lays narration takes on a track or over a finished video.

Cutting happens in two steps. `plan` decides and writes the cut down, so you can read or change it. `render` makes the file. Every cut is placed in a silence, falls on a whole frame and gets a 6 ms fade. The finished file is then decoded again: its frames are counted, its length is compared and every join is measured before the file gets its name.

To check a recording against its script without cutting it, use [uppercut-speech-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-speech-check). To lay music under the finished voice, use [uppercut-voice-bed-mix](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-voice-bed-mix).

## Install

```sh
pip install uppercut-speech-cut
```

macOS, Linux and Windows, Python 3.10 or later, with `ffmpeg` 6.1 or later and `ffprobe` on PATH. It installs [uppercut-transcript](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-transcript) and [uppercut-speech-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-speech-check). Finding filler words and mistakes needs word times from a speech recogniser. Pauses and marked parts do not.

## Use

A 17 second recording where the speaker stops, says "sorry, let me start that again" and later waits three seconds:

```
$ speech-cut plan talk.mp4 cut.json --words talk.json
cut     0:00.00 to 0:08.57, 8.6 s, retake: now the first step is to cut the video sorry let me start that again
cut     0:10.97 to 0:13.57, 2.6 s, pause
cut     0:15.37 to 0:17.00, 1.6 s, silence at the end
0:17.00 becomes 0:04.27 in 2 pieces

$ speech-cut render cut.json short.mp4 --captions short.srt
short.mp4: 0:04.27, 128 frames
short.srt
```

Narration takes, one after the other or each at its own time over a video:

```
$ speech-cut lay voice.wav 1.wav 2.wav --gap 0.4
voice.wav: 0:09.63

$ speech-cut lay narrated.mp4 1.wav 2.wav --at 0.5,0:08 --over talk.mp4 --keep-sound -20
narrated.mp4: 0:17.00
```

The same in Python, with chapters:

```python
from fractions import Fraction
from pathlib import Path
from uppercut_speech_check import read_levels
from uppercut_speech_cut import Chapter, CutRules, cut_chapters, plan_cut, render_cut
from uppercut_transcript import group_words, read_transcript, write_captions

talk = Path("talk.mp4")
words = read_transcript(Path("talk.json")).words
plan = plan_cut(words, read_levels(talk), Fraction(30), CutRules(keep_pause_ms=200))
result = render_cut(plan.cut, {"talk": talk}, Path("short.mp4"))
write_captions(Path("short.vtt"), group_words(plan.words, until_ms=result.duration_ms))
print(cut_chapters(plan.cut, [Chapter(0, "Read the words"), Chapter(13_000, "Cut the video")]))
```

```
(Chapter(start_ms=0, title='Read the words'), Chapter(start_ms=2333, title='Cut the video'))
```

## Options of plan

| Option | `CutRules` or `plan_cut` | Default | |
| --- | --- | --- | --- |
| `--words FILE` | `words` | None | Word times, as `.json` or `.vtt` |
| `--max-pause SECONDS` | `max_pause_ms` | 0.7 | A longer pause is shortened |
| `--keep-pause SECONDS` | `keep_pause_ms` | 0.3 | What stays of it, half on each side |
| `--lead`, `--tail` | `lead_ms`, `tail_ms` | 0.2, 0.5 | Silence kept before the first and after the last word |
| `--silence-db DB` | `silence_db` | -45 | Anything quieter is silence |
| `--restarts cut\|suggest\|ignore` | `restarts` | `suggest` | A sentence that starts again with the same three words, when nothing was said about it |
| `--remove FROM-TO` | `remove` | | A part that goes, such as `1:02.5-1:10`. Can be given more than once |
| `--protect FROM-TO` | `protect` | | A part nothing touches |
| `--select FROM-TO` | `select` | | Keeps only these parts, in the order given |
| `--fps RATE` | `fps` | The recording's | Frame rate of the result, such as `30000/1001` |
| | `fillers`, `retake_phrases` | English | Words that go, and what is said after a mistake |

`render` takes `--captions FILE` (`.srt`, `.vtt` or word `.json`, more than once), `--encoder` with ffmpeg's arguments for the picture (`-c:v libx264 -preset medium -crf 17 -pix_fmt yuv420p`) and `--filter` with an ffmpeg filter such as a crop. The ending of the result decides what it is: `.mp4`, `.mov` and `.mkv` are videos, `.wav`, `.m4a`, `.mp3` and `.flac` are sound alone.

`lay` takes `--at` with a start for each take, or `--lead`, `--gap` and `--tail` (0.2, 0.4 and 0.5 seconds). `--over VIDEO` copies the picture of a video as it is and puts the voice over it, and `--keep-sound DB` leaves the video's own sound under the voice.

## Functions

| | |
| --- | --- |
| `plan_cut(words, levels, fps, rules, remove=, protect=, select=)` | A `Plan`: the `cut`, the `words` that are left at their new times, and what was `removed` and `suggested` |
| `render_cut(cut, sources, out, options)` | Makes the file and returns what was measured in it |
| `Cut`, `Piece`, `Gap`, `join_cuts` | A cut by hand: frames of one or more recordings, with silence between them |
| `in_a_row`, `at_times` | A cut of whole takes, with gaps or at set times. Raises when one would talk over the next |
| `lay_over(voice, picture, out, picture_sound_db=)` | A voice track over a finished video |
| `cut_words`, `cut_cues`, `cut_chapters` | Words, captions or chapters of the recording at their time in the result |
| `chapter_list(chapters, duration_ms)` | Chapters as text for a YouTube description. Raises when YouTube would ignore them |
| `read_plan`, `write_plan`, `read_media` | Plans on disk, and the length, size and frame rate of a file |

A cut that cannot be planned or made raises `SpeechCutError`.

## Rules it keeps

- The times of a recogniser can be a third of a second off, so only the middle of a word is trusted. The cut goes in the measured silence next to it.
- A filler word that runs into its neighbours is only suggested. A marked part or a retake without a silence next to it is still cut, at the quietest moment, and `plan` prints a warning with the time.
- Picture and sound are cut by frame number, counted from the start, so they do not drift apart over many pieces. A recording with a varying frame rate is read on an even clock.
- When something fails, the old result is still there and nothing half made is left behind.
- A recording is never written to, and neither is any other file that a result is made of. Naming one as the result is an error.
- A recording that is damaged or cut off is an error, and so is a piece past its end. Neither turns into silence.

## Exit codes

| Code | |
| --- | --- |
| 0 | Done |
| 1 | The file was made, but there is sound on a join: listen to the times it prints |
| 2 | Nothing was made |

## Limits

- Loud music or noise under the voice leaves no silence to cut in. `plan` then stops and says how quiet the recording gets. Raise `--silence-db`, or cut the voice before the music goes under it.
- Retake phrases and filler words are English. A mistake without such a phrase is only found when the sentence starts again with the same three words.
- The picture is encoded again. A jump in the picture at each cut stays visible: hide it with other footage or a zoom.
- Sound comes out at 48 kHz, in mono or stereo. It does not change the loudness.
- Only the first picture and the first sound track of a recording are used.
- Tested with the x264 encoder, not with a hardware encoder.
- It writes no project files for a video editor.

## License

MIT
