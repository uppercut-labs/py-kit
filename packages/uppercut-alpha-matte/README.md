# uppercut-alpha-matte

Gets real transparency out of the same picture or video rendered over two or more flat backgrounds, and writes files that keep it: ProRes 4444, VP9, FFV1 or PNG. When there is only one render, it can key out one color and take that color out of the edges.

Two renders are better than any key. What changes between the picture over black and the picture over white is exactly what shines through, so soft edges, shadows and half transparent parts come out right.

## Install

```sh
pip install uppercut-alpha-matte
```

macOS, Linux and Windows, Python 3.10 or later, and ffmpeg 5.1 or later with `ffprobe` on `PATH`. It installs numpy, Pillow and [uppercut-rawvideo-decoder](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-rawvideo-decoder).

## Use

```console
$ alpha-matte video '#000000=over-black.mkv' '#ffffff=over-white.mkv' --out plate.mov --out plate.webm --size 384x256
12 frames to plate.mov, plate.webm
$ alpha-matte check plate.mov plate.webm
plate.mov: prores yuva444p12le, 12 frames, alpha 0 to 255 with soft edges
plate.webm: vp9 yuv420p, 12 frames, alpha 0 to 255 with soft edges
$ alpha-matte image --on logo-on-blue.png --on logo-on-white.png --out logo.png
logo.png: 9.7% opaque, 19.4% partly, 70.9% clear
$ alpha-matte key logo-on-green.png --color '#00c828' --out keyed.png
keyed.png: 11.7% opaque, 17.2% partly, 71.0% clear
$ alpha-matte defects speaker-cut.png
speaker-cut.png: hole, 90x110 at 340,450
speaker-cut.png: cut straight by the left edge, 2x608 at 0,392
```

| Output name | What is written |
| --- | --- |
| `.mov` | ProRes 4444 with 16-bit alpha |
| `.webm` | VP9 with alpha, for browsers |
| `.mkv` | FFV1, without loss |
| `frame%05d.png` | A numbered row of pictures |
| `.mp4` | H.264 over a checkerboard, to look at. It has no transparency |

`--fps` repeats or drops frames for another rate, `--scale-flags neighbor` keeps pixel art in whole blocks, `--skip` leaves out frames at the start of every pass, `--crf` sets the quality of `.webm` and `.mp4`. `--snap 0.02` cleans up renders that were stored with loss.

Exit code 0 means done or checked, 1 that it failed, 2 a wrong command.

## From Python

| Name | What it does |
| --- | --- |
| `difference_matte(pictures, backgrounds)` | Straight RGBA from two or more renders |
| `key_matte(picture, color, method=)` | Straight RGBA from one. `hue` for a colored key, `distance` for a grey one |
| `recomposite_error(rgba, pictures, backgrounds)` | How far the matte is off when it is laid back, 0 to 255 |
| `over(rgba, color)`, `corner_color(picture)` | The picture on a flat color, and the color of a flat background |
| `cutout_defects(picture, smallest=)` | The places to look at in a cut-out that a background remover made: holes, and sides the photo's edge cut straight. Each is a `Defect(kind, side, box)` |
| `matte_videos(passes, outputs)` | The `video` command |
| `AlphaWriter(output, size, frame_rate)` | Writes RGBA frames of your own into one of the files above |
| `check_alpha(path)` | Decodes a file and says what its transparency is like, or raises when it has none |

```python
from pathlib import Path
from uppercut_alpha_matte import AlphaWriter, Output, check_alpha

with AlphaWriter(Output(Path("title.mov")), (1920, 1080), 24) as writer:
    for frame in frames:  # height x width x 4, uint8, straight alpha
        writer.write(frame)
print(check_alpha("title.mov"))
```

## Rules it keeps

- Pictures go in and out with straight alpha. For scaling they are weighted with alpha and divided again after it, so the black of clear pixels does not get into soft edges.
- Every frame of a video is laid back over its backgrounds. When one is more than 12 of 255 off, the passes do not show the same thing, and it stops there. `--max-error` changes that. Passes of different length are an error too.
- Light that is only added, such as a glow, keeps its look over dark backgrounds.
- Colors are stored with the BT.709 matrix and tagged so. Left alone, ffmpeg uses the one for standard definition and writes no tag, and an editor then shows other colors.
- A file gets its name only when ffmpeg ended well. It is then decoded again: all frames must be there, and the alpha must reach as far as what was written.
- A render is never written over. Naming one as the output is an error.
- `check` reads VP8 and VP9 with the decoders of libvpx. ffmpeg's own drop the transparency without a word, and `ffprobe` calls such a file `yuv420p`.

## Limits

- `defects` cannot tell a hole where a cup was from the gap between an arm and the body. It names the place, and you look.
- A key cannot tell a pale edge from a half transparent one, and takes away everything that has its color.
- It does not write HEVC with alpha. `check` can read it with ffmpeg 7.1 or later; older versions show such a file as opaque.
- The arithmetic is done on 8-bit frames.

## License

MIT
