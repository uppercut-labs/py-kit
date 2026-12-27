# uppercut-speech-text

Two jobs around text-to-speech narration. `differences` compares a script with what a speech recogniser heard and tells a wrong word from another way of writing the same sound. `spoken` turns written text into the line a voice should read. Standard library only, English.

To check a recording against its script line by line, with times and the sound itself, use [uppercut-speech-check](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-speech-check).

```sh
pip install uppercut-speech-text
```

## Compare a script with a transcript

```python
from uppercut_speech_text import differences

differences("It costs $200 a year.", "It costs two hundred dollars a year.")
# []
differences("You should never delete the lock file.", "You should delete the lock file.")
# [{"kind": "real", "expected": "never", "heard": "", "at": 2}]
differences("Press the time stamp over there.", "Press the timestamp over their.")
# [{"kind": "spelling", "expected": "time stamp", "heard": "timestamp", "at": 2},
#  {"kind": "spelling", "expected": "there", "heard": "their", "at": 5}]
```

A word error rate cannot make this split. A dropped "never" is 8% of a 13-word sentence, so a 15% limit passes it, while "$200" for "two hundred dollars" scores 43% and fails. Here both sides are put in one form first: numbers, years, decimals, money, percent, units, times, ordinals, decades, symbols, `C++` and `C#`. What is left is `real` (another, a missing or an extra word) or `spelling` (a homophone, joined or split words, British and American spelling, a variant from the glossary).

## Write the line a voice should read

```python
from uppercut_speech_text import spoken

spoken("In 1991 it cost $3.50 — now GPT-5.6 runs 40x faster.")
# "In nineteen ninety-one it cost three dollars and fifty cents, now G P T five point six runs forty times faster."
```

Keep the written line for captions and the screen, and give the voice this one. Em dashes become commas, because cloned voices pause unpredictably on them. Everything `spoken` writes reads back as the same words in `differences`.

## Glossary

```json
{"terms": [{"canonical": "Kemeny", "variants": ["Kemeni"], "why": "a name recognisers miss", "spoken": "KEM uh nee"}]}
```

`variants` are spellings a recogniser may produce; they count as the term and are reported as `spelling`. `spoken` is optional and wins over every rule in `spoken()`. `load_glossary(path)` reads and checks the file, and raises `GlossaryError` naming the incomplete term.

## Functions

| Name | What it does |
| --- | --- |
| `differences(expected, heard, glossary=None)` | A list of `{"kind", "expected", "heard", "at"}` in script order; `at` is the word index |
| `normalise(text)` | The words of a text as they sound, numbers as digits |
| `spoken(written, glossary=None)` | The line for the voice |
| `load_glossary(path)` | A checked glossary |

## Command line

```sh
uppercut-speech-text compare "Never delete it." "Delete it."      # prints each difference; exit 1 on a real one
uppercut-speech-text say "In 1991."                               # In nineteen ninety-one.
```

## License

MIT
