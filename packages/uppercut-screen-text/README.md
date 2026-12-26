# uppercut-screen-text

Reads the text on video frames. It answers two questions about screen footage: is anything private readable, even for
one frame past the cover meant to hide it, and is the text large enough to read where it will be watched.

```sh
pip install uppercut-screen-text
```

Python 3.10 or newer. The OCR engine is RapidOCR 3.10 (PP-OCRv6 small) on ONNX Runtime; its models ship in the wheel,
so reading needs no system program and no download. Video input needs `ffmpeg` and `ffprobe`: pass `ffmpeg=` and
`ffprobe=` to use a particular build.

## Find private text

```python
from uppercut_screen_text import check, cover_command, load_patterns

patterns = load_patterns("private.txt")      # one regular expression per line, plus the private-network built-ins
report = check("cut.mp4", patterns, windows=[(12.0, 19.5)])   # the stretches already covered
for leak in report.leaks:
    print(leak.first, leak.end, leak.pattern, leak.texts, leak.box, "cover", leak.cover)
if not report.ok:
    command = cover_command("cut.mp4", report.covers)        # paints the covers black
```

Built in: localhost, loopback addresses (127.x, 0.0.0.0, [::1]), private addresses (10.x, 172.16-31.x, 192.168.x,
169.254.x, 100.64-127.x) and tailnet names. `compile_patterns(private_network=False)` takes only your own.

Frames read: every frame within `edge` (0.6 s) of each end of a covered window, one every `step` (0.25 s) elsewhere,
and the frame where a still picture suddenly changes. A hit is walked back and forward to its first and last frame.
Each cover is the leak plus `pad` (0.5 s) each side: in a real edit, cover windows ending on the last detected frame
let 5 to 14 frames through.

## Read a frame, measure the text

| Name | What it does |
| --- | --- |
| `Reader()` | `reader(gray)` returns `Line(text, box, score)` for one 8-bit gray frame, reusing a tile's reading while fewer than 8 of its pixels move by more than 6 grey levels |
| `probe`, `frames`, `grab` | Frame times, every frame, or the frame at a time, as gray numpy arrays |
| `cap_height(gray, box)` | Cap height in pixels of one line, measured from its ink |
| `punch_in(box, cap, min_cap, width, size)` | The crop that brings a line up to `min_cap` pixels when drawn `width` wide |

## Measured

On synthetic frames (2026-12-26):

- Recall: 128 of 128 planted strings (private addresses, a tailnet name, an email, a heading) from 16 busy 1920x1080
  frames at 11, 13, 16 and 22 px, light and dark. `rapidocr-onnxruntime` 1.4.4 read 118 of 128.
- Tiles: one line at 13, 18, 24 or 40 px on an otherwise blank 1920x1080 frame: read whole, 5 of 16 lines; read as
  four tiles of 1060x570, 16 of 16. A 3840x2160 frame read whole returned no text for two small lines.
- Speed: 2.0 s for a sparse 1920x1080 frame and 3.8 s for a busy one on a loaded 20-thread desktop CPU. Capping
  detection at 1280 px read 54 of 64, so tiles keep the frame's own pixels.

## Errors

`ValueError` for a file with no video or one that does not decode, a bad expression, or a time past the end.

## License

MIT
