# uppercut-transcript

One shape for timed words and captions. It reads the word JSON that speech recognisers and video tools write, breaks words into captions a person can read, and reads and writes SRT and WebVTT.

Hand-written caption code tends to go wrong in the same places: a time just under a minute prints as `00:00:60,000`, `$1` and `.93` land in two captions, `&` breaks a WebVTT file, and one word is left alone in the last caption. Times here are whole milliseconds from the moment they are read, so those times cannot be printed.

Use it to read, check and convert caption files and recogniser output. When the captions should also turn spoken numbers into numerals, keep names on one line, or fit a font's drawn width, use [uppercut-caption-groups](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-caption-groups).

This is the Python half. The TypeScript half, [`@uppercut-labs/transcript`](https://github.com/uppercut-labs/js-kit/tree/main/packages/transcript), reads and writes the same files in a browser, in Node and in Cloudflare Workers, but does not break words into captions. Both pass the same cases.

## Install

```sh
pip install uppercut-transcript
```

macOS, Linux and Windows, Python 3.10 or later. No dependencies. The command is `transcript`.

## Use

`talk.json`, as a recogniser wrote it:

```json
[
  {"text": "It", "start": 57.9, "end": 58.1}, {"text": "costs", "start": 58.1, "end": 58.4},
  {"text": "$1", "start": 58.4, "end": 58.7}, {"text": ".93", "start": 58.7, "end": 59.1},
  {"text": "with", "start": 59.1, "end": 59.3}, {"text": "chat", "start": 59.3, "end": 59.6},
  {"text": "gpt.", "start": 59.6, "end": 59.9996}, {"text": "Next.", "start": 61.2, "end": 61.5}
]
```

```sh
transcript write talk.json talk.srt talk.vtt --fix "chat gpt=ChatGPT"
transcript check talk.srt --max-cps 17
```

`talk.srt`:

```
1
00:00:57,900 --> 00:01:00,000
It costs $1.93 with ChatGPT.

2
00:01:01,200 --> 00:01:01,500
Next.
```

The same in Python:

```python
from pathlib import Path
from uppercut_transcript import CaptionStyle, group_words, read_transcript, replace_words, write_captions

words = replace_words(read_transcript(Path("talk.json")).words, [("chat gpt", "ChatGPT")])
write_captions(Path("talk.srt"), group_words(words, CaptionStyle(max_chars=34, max_lines=1, max_cps=17)))
```

## What it reads

| Shape | Written by |
| --- | --- |
| `{"segments": [{"start", "end", "text", "words": [[start, end, word, probability]]}]}` | Scripts around faster-whisper |
| `{"segments": [{"words": [{"word", "start", "end", "probability"}]}]}` | Whisper's own JSON |
| `[{"text", "start", "end"}]` | HTML video tools |
| `{"words": [{"text", "start_ms", "end_ms"}]}` | Recorders that count in milliseconds |
| `[{"w", "s", "e"}]`, `[["word", start, end]]` | Short forms, on their own or inside another list |
| `{"beats": [...]}`, `{"word_timestamps": [...]}` | The same words under another name |
| `.srt` and `.vtt` | Captions. Word times inside WebVTT lines (`<00:00:01.200><c>`) become words |

Seconds become milliseconds once, halves rounded up. Pieces that a recogniser split off a word are joined to it: `$1` `.93`, `$50` `,000`, `one` `-time`, `50` `%`. Automatic captions that roll, where each caption repeats the line above it, come back with each line once.

A file that would be misread is refused, and the message says where: a time that is missing, below zero or text, an end before its start, words out of order, a segment that has text but lost its word times, a caption time such as `00:00:60,000`, text that belongs to no caption.

## Breaking words into captions

`group_words(words, style)` starts a new caption after a long pause and at the end of a sentence. Between those it shares the words out over as few captions as possible, of about the same length, and stops at a comma when it can.

| `CaptionStyle` | Option | Default | |
| --- | --- | --- | --- |
| `max_chars`, `max_lines` | `--max-chars`, `--max-lines` | 42, 2 | The box a caption has to fit. A word wider than a line is an error |
| `max_words` | `--max-words` | No limit | Most words in a caption |
| `max_ms` | `--max-seconds` | 7000 | Longest caption. Only a single word may last longer |
| `gap_ms` | `--gap` | 350 | A longer pause starts a new caption |
| `break_after` | | `.?!` | A word that ends with one of these ends its caption |
| `max_cps` | `--max-cps` | No limit | Characters a second a viewer can read. A faster caption stays up into the pause after it |
| `min_ms` | `--min-seconds` | 0 | Shortest caption, where the next one leaves room |
| `between_ms` | | 0 | Left empty between two captions |

`until_ms` is the end of the recording: no caption stays up past it.

## Functions

| Function | |
| --- | --- |
| `parse_transcript(value)` | Decoded JSON to a `Transcript` with `words` and `phrases` |
| `read_transcript(path)` | The same from a `.json`, `.srt` or `.vtt` file |
| `parse_srt`, `parse_vtt` | Text to captions |
| `srt_text`, `vtt_text` | Captions to text. WebVTT gets `&`, `<` and `>` escaped |
| `read_captions`, `write_captions`, `write_words` | Files, by their ending |
| `check_cues(cues)` | Raises for no captions, an empty one, one with no length, or two at once. Both writers call it first |
| `group_words`, `wrap_lines`, `too_fast` | Captions from words |
| `replace_words(words, fixes)` | Misheard phrases put right. The new words share the time of the old ones |
| `spread_words(text, start_ms, end_ms)` | Words for a text that has no word times, by length. Pass them to `group_words` |
| `to_ms`, `parse_time`, `srt_time`, `vtt_time`, `ass_time` | Times |

A problem raises `TranscriptError`, a `ValueError`.

## Exit codes

| Code | |
| --- | --- |
| 0 | Written, or the captions are fine |
| 1 | `check` found a problem: a broken file, no captions, two at once, or one that is too fast |
| 2 | A file could not be read or written, or an option is wrong |

## Limits

- Words are joined with spaces, so languages written without them come out wrong.
- A full stop ends a caption, also after `Dr.` and `e.g.`.
- Positions, colours and voices in WebVTT are left out when it reads a file.

## License

MIT
