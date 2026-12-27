# uppercut-caption-groups

Turns word timings into caption lines. Numbers become numerals, names stay on one line, split tokens are joined, and every line is up long enough to read. Burned captions and subtitle files come from the same lines, so they always match. Standard library only.

To read or check SRT and WebVTT files, or recogniser output in many shapes, use [uppercut-transcript](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-transcript).

## Install

```sh
pip install uppercut-caption-groups
```

Requires Python 3.10 or newer. Fitting lines by their drawn width with `--font` needs Pillow: `pip install "uppercut-caption-groups[fonts]"`.

## Example

```sh
caption-groups words.json -o captions.srt -o captions.vtt -o captions.json
```

```python
from uppercut_caption_groups import group, load_words, srt

lines = group(load_words("words.json"), max_chars=42, max_words=7, max_gap=0.6)
print(lines[0])  # {"start": 0.0, "end": 1.9, "text": "Version 6.1 costs $3.63", "words": [...]}
open("captions.srt", "w", encoding="utf-8").write(srt(lines))
```

`words.json` is a list of `{"text", "start", "end"}`, or `{"words": [...]}`, or Whisper-style segments with `[start, end, text]` words. Times are seconds.

## What group() does

1. Joins tokens a recogniser split: `6` `.1` is `6.1`, `$1` `.93` is `$1.93`, `large` `-scale` is `large-scale`, `example` `.com` is `example.com`.
2. Applies your `fixes`, however the recogniser split the phrase, then writes spoken numbers as numerals: `three dollars and 63 cents` is `$3.63`, `twenty twenty six` is `2026`, `fifty percent` is `50%`, `eighty x` is `80×`. `one` stays a word unless it counts something (`one dollar`, `one hundred`). A fix can also be written against the text with its numerals (`3 tools`). One that matches nothing raises `OptionsError` with the closest words and their time.
3. Keeps a name with its number (`Opus 5.5`), a run of capitalised words, and every phrase in `keep` on one line.
4. Breaks at sentence ends and at pauses longer than `max_gap`, then picks the fewest lines that fit and the most even ones, and avoids ending a line on a word such as `the` or `of`.
5. Holds each line at least `min_hold` seconds, up to the start of the next. A line the speech runs past joins its neighbour as a caption of two rows.

## Functions

| Function | What it does |
| --- | --- |
| `group(words, max_chars=42, max_words=7, max_gap=0.6, *, keep, fixes, icons, numbers=True, min_hold=1.0, hang=0.4, measure, max_width)` | The caption lines as `[{"start", "end", "text", "words"}]`. With `measure(text)` and `max_width`, lines fit by drawn width |
| `load_words(path, edl=None)` | Reads any of the word files above, joins split words with `join_split`, and places the words on a cut when `edl` is given |
| `retime(words, edl)` | Source-clock words on the cut timeline. `edl` is a list of `[in, out]` ranges or `{"fps", "keep": [{"in", "out"} or {"gap"}]}` |
| `normalise(words, fixes, icons, numbers=True)` | Steps 1 and 2 alone |
| `join_split_tokens(words)`, `numerals(words)` | The numbers and hyphens of step 1, and the numerals of step 2 |
| `join_split(words, text="text", end="end")`, `split_off(words, i, text="text")` | One word for each that a transcript wrote as several tokens (`node` `.js`, `and` `/or`), and the test for one token. Both go by the leading spaces Whisper keeps on its words. `text` and `end` name the keys |
| `srt(lines, max_chars=42)`, `vtt(lines, max_chars=42)` | Subtitle text. A line longer than `max_chars` is written as two even rows |
| `direction(text)` | `rtl` or `ltr` from the first letter that has a direction, for an HTML `dir` attribute |
| `load_options(path)` | Reads `{"fixes", "keep", "icons", "numbers"}` for one recording from a JSON file, ready for `group(words, **options)`. `numbers` is `numerals` or `spoken` |

`icons` maps a spoken phrase to pictures, for game notation, keys or logos: `{"3 h": ["3.svg", "h.svg"]}`. The word that comes back for that phrase carries `"icons"`, and its text is the alt text.

## Command line

`caption-groups WORDS.json -o FILE` takes `--options`, `--edl`, `--max-chars`, `--max-words`, `--max-gap`, `--min-hold`, `--numbers numerals|spoken`, and `--font`, `--px` and `--max-width`. The suffix of each `-o` picks SRT, WebVTT or JSON. `--numbers` wins over the options file. It prints the shortest hold and lists lines under `--min-hold`. A fix that matches nothing, or an options file with another key or value, exits with status 1.

## Errors

`OptionsError`, a `ValueError`, when an options file has an unknown key, `numbers` is neither `numerals` nor `spoken`, or a fix matches nothing in the words. A fix whose result is already in the words passes with a logged warning.

## Limits

Numerals are read from English number words. Text in other languages keeps its words and is grouped the same way.

## Tests

`pytest` runs the numbers, grouping, cut placement and the command line on made-up speech. No network is needed.

## License

MIT
