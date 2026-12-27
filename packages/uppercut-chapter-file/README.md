# uppercut-chapter-file

One JSON file for the chapters of a recorded song or video, with a command that checks it, and conversion from and to YouTube chapter text, ffprobe and yt-dlp. Python standard library only.

```json
{
  "$schema": "https://vidchopper.app/schemas/chapter-config/v1/schema.json",
  "version": 1,
  "chapters": [
    { "name": "Opening", "start": "00:00:00.000", "end": "00:01:15.500" },
    { "name": "Finale", "start": "00:01:15.500", "end": "00:08:42.000", "outputName": "Finale Clean" }
  ]
}
```

This is version 1 of the chapter file of [VidChopper](https://vidchopper.app), a program that cuts videos by it. Programs that write such a file on their own come to disagree about small things, such as whether `"90"` is a time. The rule is written down below.

## Install

```sh
pip install uppercut-chapter-file
```

macOS, Linux and Windows, Python 3.10 or later.

## Use

```sh
chapter-file check finals.json --duration 785.25
```

```text
finals.json: ok
```

And an older file:

```text
old.json: older form: output-folder: output.folder
old.json: older form: milliseconds-as-text: chapters[0].end
old.json: too-short: chapters[0]: shorter than a second
```

| Command | What it does |
| --- | --- |
| `chapter-file check FILE...` | Says whether files keep the rule. `--duration SECONDS` also looks for chapters past the end of the recording, `--youtube` for what YouTube would not show |
| `chapter-file convert FILE` | Reads a chapter file, YouTube text, or the JSON of ffprobe or yt-dlp, and prints a chapter file. `-` is stdin |
| `chapter-file convert FILE --to youtube` | Prints `0:00 Title` lines for a description, or says why YouTube would not show them |

YouTube text has no ends, so converting it needs `--duration`. Exit codes: 0 all good, 1 a file is wrong or cannot be converted, 2 wrong usage or no such file.

```sh
ffprobe -v error -show_chapters -of json song.m4a | chapter-file convert -
```

From Python:

```python
from pathlib import Path
from uppercut_chapter_file import chapters_to_text, parse_chapter_file, timeline_problems

file = parse_chapter_file(Path("finals.json").read_bytes())
for problem in timeline_problems(file.chapters, duration_ms=785_250):
    print(problem)
print(chapters_to_text(file.chapters))
```

| Function | |
| --- | --- |
| `parse_chapter_file(text)` | A `ChapterFile`. Raises `ChapterFileError`, with `rule` and `where` |
| `read_chapters(value)` | The same for a value that is already parsed |
| `file.chapters`, `.output`, `.encoder`, `.notes` | Times are whole milliseconds. `notes` are the older forms found |
| `timeline_problems(chapters, duration_ms)` | Order, overlap, length |
| `format_chapter_file(file)` | Refuses to write what a reader would not take |
| `parse_time`, `format_time` | One time |
| `chapters_from_text`, `chapters_to_text`, `text_problems` | YouTube text |
| `chapters_from_media` | The `chapters` of ffprobe and yt-dlp, whose times are in seconds |

## The rule

1. UTF-8 JSON, one object: `chapters`, and if you like `$schema`, `version` (1), `output` and `encoder`. No other fields anywhere. A reader refuses them, so a misspelled field is noticed.
2. Each chapter has a `name`, a `start` and an `end`, and may have an `outputName` for the file it is cut into. None of them is blank.
3. A time is `MM:SS`, `MM:SS.mmm`, `HH:MM:SS` or `HH:MM:SS.mmm`, or whole milliseconds as a number. Minutes and seconds stop at 59, hours do not stop. `.5` is half a second.
4. Chapters are in order, 1 to 255 of them, each at least a second long, and none starts before the one before it ends. Gaps are fine. The last ends no later than the recording.
5. `output.folder` is one folder name beside the recording, with `%source%` for the recording's name: no path and no drive. `output.namingPattern` may use `%index%`, `%name%` and `%source%`.
6. `encoder` has `crf` and `cq` (0 to 51), `preset`, and `threads` (0 to 255).
7. `$schema` is a hint for editors. Readers take any text there, and never fetch it.

A program writes only that, and writes every time as `HH:MM:SS.mmm`. A reader also opens files with these older forms and lists them in `notes`, and `check` reports them:

| Note | What the file has |
| --- | --- |
| `milliseconds-as-text` | A time as text without a colon, such as `"90"`, which is 90 milliseconds |
| `loose-time` | Spaces around a time, or seconds of one digit |
| `output-folder` | An output folder that is a path. A program that cuts must refuse it |

The package holds a JSON schema of it, `chapter-file-1.schema.json`. A schema cannot say that chapters are in order or a second long; the reader and `timeline_problems` do.

## The other forms

- **YouTube text**: lines that begin with a time, with or without a dash after it, or all on one line with ` | ` between them. Other lines are passed over, so a whole description will do. A time without a title, or one like `1:75`, is an error: passing over it would make the chapter before it too long. Minutes may go past 59 when there are no hours. YouTube shows chapters only when the first is at 0:00, there are three or more, and each is at least 10 seconds.
- **ffprobe and yt-dlp**: a `chapters` list with `start_time`, `end_time` and a title. A chapter without a title is called "Chapter 3".

## Limits

- A field that is there twice counts by its last value. Half a character such as `\ud83d` makes a file unreadable.
- No YAML. Some YAML libraries read `1:30` without quotes as the number 90, so parse it yourself and give `read_chapters` the value.
- It does not write chapters into a media file. ffmpeg does that.

## License

MIT
