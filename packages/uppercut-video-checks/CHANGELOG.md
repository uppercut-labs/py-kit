# Changelog

## 1.1.2

- `FrameSeries.cuts` no longer takes a title that appears over fast motion for a cut, which 1.1.1 did. A cut has to change over half of the picture by more than its movement does.

## 1.1.1

- `FrameSeries.cuts` finds the cuts between two shots that both move fast. It asked each cut to stand out from the change around it, and missed 21 of the 132 cuts of a finished music video, so those shots were measured as one. It finds all 132 now. Across 23 videos and game captures it added 43 real cuts and one that wasn't, a word slamming in over the whole picture.

## 1.1.0

The picture checks are right on fast footage. On two finished music videos filmed inside games, 1.0.0 reported 1,400 one-frame spikes and 15 shaking windows. One of them was real, a white flash, and it is the one that 1.1.0 reports.

- `one_frame_spikes` tells a one-frame fault from something small that moves fast. It also finds faults that 1.0.0 missed: a dark panel that is blank for one frame between two screens, and a frame of another shot in similar light.
- `shake` measures a grid of squares and reports the step that a third of the picture or more takes together. A dancer who alternates on her own is movement. `Shake.share` is now that part of the picture, and `Shake.needed` is how much of it makes jitter. A shake of a few flat shapes is no longer taken for repeated frames.
- `stutter` finds a repeated frame while the camera changes speed.
- `odd_first_frames` asks for a change of colour over most of the picture, which a missing grade makes and a burst of light on the second frame does not.
- New: `shakes(path, windows)` measures many windows of a file in one pass, `pictures_at(path, times)` reads many frames in one pass, and `gray_windows` and `frame_times` are what they are built on. 896 pictures of a three-minute 4K video took 18 seconds in place of 369.

## 1.0.0

First release: jitter, stutter, one-frame spikes, first frames without their grade, blank stretches, planned one-frame events, seams, hot pixels, clicks, a missing voice, mix offsets, caption timing, and what changed between two versions of a video.
