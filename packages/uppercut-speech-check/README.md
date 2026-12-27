# uppercut-speech-check

Checks a recording of a script: were the words said, are the names right, and is the sound whole. Give it the script and what a speech recogniser heard, and it names the lines to record again.

A plain comparison of two texts reports "sixteen" for `16`, "it's" for `its` and "g t e" for `GTE` as mistakes. Here numbers, years, money, units, letters, symbols and words that sound the same are read the way a voice says them, so what is left is worth listening to.

Use it on a recording, when you have word times and want the lines to record again. To compare two texts without a recording, or to write the line a text-to-speech voice should read, use [uppercut-speech-text](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-speech-text).

## Install

```sh
pip install uppercut-speech-check
```

macOS, Linux and Windows, Python 3.10 or later. It installs [uppercut-transcript](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-transcript), which reads the word times, and [uppercut-speech-text](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-speech-text), which knows units, ranges and titles. Checking the sound needs `ffmpeg` 6.1 or later and `ffprobe` on PATH; an older one does not notice every WAV that was cut off. The recogniser is yours: any that writes word times will do.

## Use

`script.txt` has one line for each part you would record again on its own:

```
Then Priya cut 16 pauses.
It's done in one go.
```

`words.json` is what the recogniser heard:

```json
[["Then", 0.4, 0.6], ["Priyanka", 0.6, 1.1], ["cut", 1.1, 1.3], ["sixteen", 1.3, 1.8], ["pauses.", 1.8, 2.3],
 ["It's", 2.9, 3.0], ["done", 3.0, 3.3], ["in", 3.3, 3.4], ["in", 3.6, 3.7], ["one", 3.7, 3.9], ["goal.", 3.9, 4.2]]
```

```
$ speech-check script.txt words.json
FAIL 1: Then Priya cut 16 pauses.
  0:00.6 name: "Priyanka" instead of "Priya"
FAIL 2: It's done in one go.
  0:03.6 repeated "in"
  0:03.9 changed: "goal." instead of "go."
2 lines, 2 failed (1,2)
```

With `--audio take.wav` the recording is measured too, and a finding looks like this:

```
FAIL sound 0:02.6 pause: 0.9 s of silence
```

In Python, for example to choose between two takes:

```python
from pathlib import Path
from uppercut_speech_check import best_take, check_speech, read_levels, read_script
from uppercut_transcript import read_transcript

script = read_script(Path("script.txt"))
takes = {
    name: check_speech(script, read_transcript(Path(f"{name}.json")).words, read_levels(Path(f"{name}.wav")))
    for name in ("take-1", "take-2")
}
print(best_take(takes))
print([result.line.identifier for result in takes["take-1"].failed])
```

## What it finds

| In the words | |
| --- | --- |
| `missing`, `changed`, `repeated` | A word that was not said, came out as another word, or was said twice |
| `name` | A name that came out as something else. One wrong name fails its line whatever the limits are |
| `extra` | Words that are not in the script. Up to three in a row are only a note, because recognisers invent words over pauses |
| `contraction` | "It's" for "it is", or the other way round |
| `spelling` | A note only: most likely the same word written differently, such as "center" and "centre" |

Names are the words with a capital inside a sentence. Add others with `--name`.

| In the sound | |
| --- | --- |
| `silent` | Nothing is louder than the silence limit |
| `clipped start`, `clipped end` | The voice is already going at the first moment, or still going at the last |
| `silence at the start`, `silence at the end`, `pause` | More than two seconds without sound |
| `clipping` | The wave is flattened at full scale |
| `slow`, `fast` | Fewer than 120 or more than 200 words a minute |

## Options

| Option | `Limits` | Default | |
| --- | --- | --- | --- |
| `--audio FILE` | | | The recording, to check the sound as well |
| `--same-as FILE` | | | JSON with spellings that count as the right word: `{"heard": "meant"}`, or `{"terms": [{"canonical": "meant", "variants": ["heard"]}]}` |
| `--name NAME` | | | A name that has to come out right. Can be given more than once |
| `--max-error-rate SHARE` | `max_error_rate` | 0 | Share of wrong words a line may have |
| `--allow-contractions` | `allowed` | Off | Contractions become notes. In Python, any kinds |
| `--silence-db DB` | `silence_db` | -45 | Anything quieter is silence |
| `--max-pause SECONDS` | `max_pause_ms` | 2 | Longest pause inside the recording |
| `--pace SLOWEST-FASTEST` | `pace_wpm` | 120-200 | Words a minute |
| `--json FILE` | | | Also writes the whole report |
| | `max_extra_words`, `max_edge_silence_ms` | 3, 2000 | Extra words in a row, and silence at either end |

The script can also be a `.json` list of texts, or of objects with `text` and an `id`, on its own or under `sentences`.

## Functions

| | |
| --- | --- |
| `check_speech(script, words, levels, names=, same_as=, limits=)` | The whole check, as a `SpeechReport` with `passed`, `failed`, `lines`, `sound` and `pace_wpm` |
| `compare(script, words, names=, same_as=)` | Only the words: one `LineResult` for each line, with its differences and `error_rate` |
| `failing(result, limits)` | The differences that count against a line |
| `best_take(reports, target_wpm=160)` | The name of the take with the fewest failed lines, then the fewest sound problems, then the nearest pace |
| `read_levels(path)` | The loudness of a recording in 10 ms steps, with `silences`, `sound` and `loudest` |
| `normalise(words, same_as)` | The words the way a voice says them |
| `read_script`, `read_same_as` | The files above |

A check that cannot run raises `SpeechCheckError`: an empty script, a file without sound, a missing ffmpeg. So does a recording that is damaged or cut off, which ffmpeg by itself reads as a shorter one.

## Exit codes

| Code | |
| --- | --- |
| 0 | The recording says the script and the sound is fine |
| 1 | Something is wrong with it |
| 2 | The check could not run |

## Limits

- A finding is a place to listen to, not proof. Recognisers mishear names in particular: put the spellings yours comes up with in `--same-as`.
- The opposite happens too. A word that looks a lot like the right one, such as "causes" for "pauses", is only a note.
- Numbers, contractions and words that sound the same are English.
- It cannot hear tone, breath or a wrong stress.

## License

MIT
