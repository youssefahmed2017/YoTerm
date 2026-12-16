# YoTerm-Vids

Play videos **inside** [YoTerm](../README.md) — real, GPU-sampled frames, not
ASCII art. It decodes a video with PyAV and streams each frame to the terminal
as a YoTerm `YT;img` image, replacing the previous frame in place.

```
pip install -e .
yoterm-vids movie.mp4
```

Requires YoTerm (for actual display) and Python 3.11+. On any other terminal the
image sequences are silently ignored, so it degrades to doing nothing rather
than spewing escape-code garbage.

Playing inside YoTerm, from the bundled `cat.mp4`:

![cat.mp4 playing inside YoTerm](../docs/images/video.gif)

Space pauses it. The scrubber, the time, and a hover preview of another frame
come up over the picture:

![The same clip paused, with the scrubber and a preview thumbnail](../docs/images/video.png)

## Status

Built milestone-by-milestone:

- **M0 — Setup** ✅ CLI, logging, dependency management.
- **M1 — Decoding** ✅ streaming `Decoder`, metadata, timestamps, EOF.
- **M2 — Scheduling** ✅ drift-free pacing, frame-skip under load.
- **M3 — Image processing** ✅ RGB convert + aspect-preserving resize.
- **M4 — YT output** ✅ two paths: the `yoterm-vids <file> --play` CLI streams
  `YT;img` frames; **native `YT;vid`** in YoTerm imports this package, decodes on
  a worker thread, and feeds the renderer directly (no encode/base64 round-trip).
  Spacebar pauses with a ❚❚ indicator.
- **M5 — Controls** ✅ pause/resume (space), restart (r), frame-step (.),
  quit (q/Esc). The engine has a pausable clock, restart, and single-frame step.
- **M6 — Seeking** ✅ absolute / relative / percentage. `←`/`→` jump ±5s, digits
  `0`–`9` jump to 0–90%. Frame-accurate (keyframe seek + decode-discard), and the
  scheduler re-anchors so the timeline stays drift-free across a seek.
- **Polish** ✅ a YouTube-style overlay in native YoTerm: a modern round pause
  glyph, and a scrubber (grey track · red progress · round handle) with a time
  readout that fades in on hover and auto-hides. Hovering the bar shows a
  light-grey hover trail toward the cursor, a preview timestamp, **and a live
  thumbnail of the frame** at that point (decoded off a second container, so it
  never disturbs playback). Clicking the bar seeks there; a keyboard seek flashes
  the timestamp + red line + handle even without a hover.
- **M7 — Performance** ✅ the per-frame path went from ~12 ms to ~1.3 ms (≈10×,
  ~90% less CPU) on a 720p source. `resize.FrameProcessor` now fuses YUV→RGB and
  the scale-to-box into a **single libswscale pass** instead of converting at
  full resolution and resizing again in Pillow. A sink declares the pixel form
  it wants (`pixel_format`): YoTerm's native path asks for **raw RGBA straight
  from swscale**, so a frame reaches the GPU with no PIL image and no per-frame
  convert; the CLI still gets an RGB PIL image to JPEG-encode. The GPU texture is
  reused (`write`) across frames rather than reallocated every frame.
- **M8 — Audio** ✅ native `YT;vid` plays sound locked to the picture.
  **Audio is the master clock:** `audio.AudioDecoder` decodes + resamples the
  audio off its own container, a feed thread keeps the device fed, and the video
  scheduler paces to how much audio has actually played (`audio.AudioClock`) —
  so a late frame is invisible and audio never glitches. Pause/seek/loop keep
  A/V together. Output is a pluggable `AudioSink`; YoTerm supplies a QtMultimedia
  (`QAudioSink`) one, so there's no new dependency. `m` mutes/unmutes and
  `YT;vid;mute:True` starts muted. (The CLI stays silent for now — QAudioSink
  needs a Qt event loop it doesn't run.)
- **Fullscreen** ✅ `f` makes a `YT;vid` take over the entire terminal (`Esc`/`f`
  exits, `YT;vid;fullscreen:True` starts fullscreen). The engine re-decodes at
  the viewport size (`Player.resize`) so the picture is crisp, not an upscaled
  thumbnail; the scrubber/overlay work fullscreen too.
- M9 — Polish · M10 — Extras · … (next)

The engine (`decoder`/`scheduler`/`resize`/`player`/`audio`) is sink-agnostic,
which is why the same code drives both the CLI (`renderer.EscapeSink`) and
YoTerm's native player (a callback frame sink + a QtMultimedia audio sink in
`app.py`).

## Layout

```
yoterm_vids/
├── cli.py        argument parsing, entry point
├── decoder.py    PyAV: open, metadata, frames, timestamps
├── scheduler.py  drift-free frame timing            (M2)
├── resize.py     RGB convert + aspect-preserving fit (M3)
├── renderer.py   encode frame + emit YT;img          (M4)
├── protocols.py  YT / terminal escape-sequence builders
├── controls.py   keyboard: pause/resume/seek/quit    (M5)
├── audio.py      audio thread + A/V sync             (M8)
└── utils.py      logging, formatting
```
