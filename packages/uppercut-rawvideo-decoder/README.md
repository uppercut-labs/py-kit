# uppercut-rawvideo-decoder

Reads a video's frames from ffmpeg as numpy arrays, one after the other. To write frames into a video, use [uppercut-rawvideo-encoder](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-rawvideo-encoder).

The loop that people write by hand, `while True: data = pipe.read(size); if len(data) < size: break`, takes a file that was cut in half for a short video. Here the loop only ends well when ffmpeg has read the file to its end without an error. Otherwise it raises `DecodeError`.

## Install

```sh
pip install uppercut-rawvideo-decoder
```

macOS, Linux and Windows, Python 3.10 or later, numpy, and ffmpeg 5.1 or later with `ffprobe` on `PATH`.

## Use

```python
from uppercut_rawvideo_decoder import RawVideoDecoder

with RawVideoDecoder("final.mp4") as video:
    print(video.size, video.frame_rate)
    for frame in video:
        pass  # height x width x 3, uint8, yours to change
    print(video.frames, frame.shape)
```

```text
(1280, 720) 30
300 (720, 1280, 3)
```

Change every frame and keep the sound:

```python
from uppercut_rawvideo_decoder import RawVideoDecoder
from uppercut_rawvideo_encoder import RawVideoEncoder

BT709 = "scale=out_color_matrix=bt709:out_range=tv,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"

with (
    RawVideoDecoder("final.mp4") as video,
    RawVideoEncoder(
        "warm.mp4",
        video.size,
        video.frame_rate,
        crf=16,
        preset="medium",
        extra_inputs=["-i", "final.mp4"],
        output_args=["-vf", BT709, "-map", "0:v", "-map", "1:a?", "-c:a", "copy"],
    ) as encoder,
):
    for frame in video:
        frame[..., 2] //= 2
        encoder.write(frame)
```

Without the `BT709` line, ffmpeg turns RGB into YUV the way standard definition does it and writes no tag. A player that takes the file for HD then shows other colors: a green of (30, 200, 60) came back as (15, 173, 55).

## Options

| Argument | What it does |
| --- | --- |
| `pixel_format` | `rgb24` (default), `bgr24`, `rgba`, `bgra`, `gray`, `yuv444p` (3 x height x width), and with 16 bits `gray16le`, `rgb48le`, `rgba64le` |
| `size` | Scales to `(width, height)`. Left out, it is the size as shown, after rotation and after `filters` |
| `scale_flags` | How to scale: `bicubic` (default), `lanczos`, `area`, `neighbor` |
| `fps` | Repeats or drops frames for this constant rate |
| `start_frame` | Leaves out this many frames. Exact, also when the frame rate varies |
| `start_seconds` | Jumps to a time. Fast on long files |
| `count` | Stops after this many frames. Fewer is an error |
| `filters` | ffmpeg filters that run first, such as `["crop=640:360:0:0"]` |
| `input_args` | ffmpeg options for the input, such as `["-c:v", "libvpx-vp9"]` to read the transparency of VP9 |
| `creation_flags` | Windows only: flags for the ffmpeg process, to hide its window or lower its priority |

`video.frames` is how many frames came out so far, `video.command` the ffmpeg command. `DecodeError.frames` is how many came out before the error.

## Rules it keeps

- Every stored frame comes out once, also when the frame rate varies. ffmpeg's own habit is to repeat and drop frames to make the rate even, which moves every frame number after that. Give `fps` when you want that.
- Leaving the `with` block early stops ffmpeg and is not an error. An exception of yours goes through unchanged.
- ffmpeg's messages go to a file, so a flood of them cannot block it. The end of them is in the `DecodeError`.
- Cover art is not a video.

## Limits

- A damaged file can give some frames with damaged pixels before the error comes. Don't keep results until the loop has ended.
- With a varying frame rate you get the frames, not their times.

## License

MIT
