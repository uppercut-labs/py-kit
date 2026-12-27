# uppercut-voice-bed-mix

Lays music and sound effects under a voice, brings the mix to a set loudness, and can put it into a video without touching the picture.

The music is down before the first word and stays down in short pauses, because its gain is drawn from the times when somebody speaks. A compressor that listens to the voice comes too late for the first word and goes up and down with every breath.

It needs a voice. To bring one finished file to a loudness, use uppercut-ffmpeg-loudness alone. To make a music bed in the first place, see [uppercut-beat-grid](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-beat-grid).

## Install

```sh
pip install uppercut-voice-bed-mix
```

macOS, Linux and Windows, Python 3.10 or later, and ffmpeg 5.1 or later with `ffprobe` on `PATH`. It installs [uppercut-ffmpeg-loudness](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-ffmpeg-loudness) and [uppercut-media-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-media-check).

## Use

`plan.json`, with paths relative to itself:

```json
{
  "voice": "voice.wav",
  "beds": [{ "file": "music.mp3", "under_voice_db": 10 }],
  "effects": [{ "file": "ding.wav", "at": 0.5, "gain_db": -10 }]
}
```

```console
$ voice-bed-mix plan.json --out mix.wav --stems stems
mix.wav: -14.2 LUFS, -1.0 dBTP
  the bed is down for 2.01-6.87, 10.18-13.96 s
  the loudest peak was limited by 4.0 dB
$ voice-bed-mix plan.json --into film.mp4 --out finished.mp4
finished.mp4: -14.3 LUFS, -1.1 dBTP
  the bed is down for 2.01-6.87, 10.18-13.96 s
  the loudest peak was limited by 4.0 dB
```

| Option | What it does |
| --- | --- |
| `--out FILE` | The mix (`.wav`, `.flac`, `.m4a`, `.mp3`, `.opus`), or the video with `--into` |
| `--into VIDEO` | Writes a copy of this video with the mix as its sound |
| `--loudness LUFS`, `--true-peak DBTP` | The target, -14 and -1 when left out |
| `--stems FOLDER` | Also writes `voice.wav`, `bed.wav` and `effects.wav`, as they were before the final level |

Exit code 0 means the file was written and measured, 1 that it could not be made as asked, 2 a wrong command.

## The plan

| Name | Meaning |
| --- | --- |
| `voice` | A sound file, or a video with sound |
| `duration` | Seconds. Left out, it is the length of the voice file |
| `speech` | When somebody speaks, such as `[[2.0, 6.9], [10.2, 14.0]]`. Left out, it is found in the voice |
| `beds` | `file`, `from`, `to`, `under_voice_db` (10), `fade_in` (2 s), `fade_out` (3 s), `offset` into the file (0 s) |
| `effects` | `file`, `at`, `gain_db` (0), and `clears_bed`, which takes the music out from just before the effect until just after it |
| `ducking` | `depth_db` (12), `attack` (0.25 s), `hold` (0.3 s), `release` (0.8 s), `shortest_gap` (1.5 s) |

`under_voice_db` is how far the loudness of the bed is under that of the voice while nobody speaks. While somebody does, `depth_db` comes on top. The bed is measured where it is used, so a loud track and a quiet one end up the same. A bed that is too short starts over.

A name that the plan does not know is an error, so a typing mistake does not pass for a default.

## From Python

```python
from pathlib import Path
from uppercut_voice_bed_mix import Bed, Mix, put_in_video, render

result = render(Mix(Path("voice.wav"), beds=(Bed(Path("music.mp3")),)), "mix.wav", target_lufs=-14)
print(result.loudness.integrated, result.speech, result.limited_db)
put_in_video("film.mp4", "mix.wav", "finished.mp4")
```

## Rules it keeps

- The loudness and the peak are those of the written file, measured again after encoding. AAC can raise peaks by several dB, so when they are over, they are limited lower and the loudness is made up for, until both are right. If that cannot be done there is no file and exit code 1.
- The finished file is decoded to its end before it gets its name.
- A file that goes into the mix is never written over, also not by `--stems` in the folder it is in.
- A voice file that is cut off or damaged is an error. So are a silent voice, a silent bed and an effect outside the mix.
- Fades that are longer than their bed are shortened to fit.
- A mono voice keeps its level. ffmpeg's own way from mono to stereo makes it 3 dB quieter.

## Limits

- Speech is what is less than 20 dB under the loudness of the voice. In a recording with loud noise in the pauses, give `speech` yourself.
- Peaks far above the voice are pressed down hard to reach the target. `limited_db` says by how much.
- It has been tested with synthetic voices, not with recorded speech.
- Mixing happens in 48 kHz stereo. Surround sound is mixed down.

## License

MIT
