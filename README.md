# YoTerm

A GPU-accelerated terminal emulator for Windows, written from scratch in Python.

YoTerm parses the ANSI/VT stream itself, renders every glyph on the GPU as two
instanced triangles, and drives a real shell over Windows ConPTY. It aims for
serious VT100/VT220 conformance — and then adds a few things a cell-stepped
terminal simply can't do: **genuinely smooth text gradients**, **real inline
images**, **in-terminal video**, and **styled rectangular zones**, all drawn
on the GPU rather than faked with block characters.

![YoTerm window: GPU gradients inside the glyphs, a real photo, and a rounded zone](docs/images/window.png)

```
python app.py
```

It ships with **JetBrains Mono** so it looks the same on every machine.

## Highlights

- **GPU rendering** — a ModernGL pipeline with one instanced quad per cell, a
  glyph atlas shared across tabs, and damage tracking so an idle screen costs no
  frames. Gradient text, zones, images, and the video overlay are their own
  small GPU passes.
- **VT100 / VT220 conformance** — cursor movement, scroll regions, origin mode,
  tabs, auto-wrap, character sets (incl. DEC line-drawing and single/locking
  shifts), selective erase (DECSCA/DECSED/DECSEL), soft reset (DECSTR), device
  attributes, DECRQM, and more. All asserted by a self-checking suite (`ansi.py`)
  that asks the terminal where its own cursor ended up.
- **Unicode done properly** — correct east-asian widths, wide CJK/emoji, combining
  marks composed via NFC, and OS-quality color emoji.
- **Full color** — 16 / 256 / 24-bit truecolor, plus the usual SGR attributes
  (bold, dim, italic, underline, reverse, strike, conceal, and optional blink).
- **Windows-Terminal-style tabs** on the native window frame, with a dropdown
  menu and an in-app settings dialog. OSC 0/2 set tab titles.
- **Hyperlinks** (OSC 8) — linked text shows a dotted underline; click it to
  open (drag still selects the text normally), hovering solidifies the
  underline and shows a pointing-hand cursor. Opened via Qt's own URL handler,
  never a shell, and restricted to a safe scheme allowlist.
- **Human-editable settings** — a real Python file at `~/.yoterm_config.py`, which
  is exactly what the in-app settings dialog (Ctrl+,) writes.
- **YoTerm's own OSC sequences** (the `YT` namespace) — true gradients, images,
  video, and zones. A gradient falls back to plain text and the rest to nothing
  on any other terminal. See below.

## The `YT` sequences

YoTerm's own features live under a custom OSC namespace, `ESC ] YT ; ... ST`.
Because unrecognized OSC is silently swallowed by every conformant terminal, a
gradient falls back to plain text and an image, video, or zone to nothing —
never to escape-code garbage. A program can feature-detect first with the
handshake.

```sh
# Capability handshake — YoTerm replies with its version + feature list
printf '\e]YT;?\e\\'

# True gradient text: the colour is interpolated per-vertex across the whole run,
# so it changes *inside* each glyph — not the per-cell stepping of ANSI tricks.
printf '\e]YT;gradient;#00aaff;#ff00aa\e\\SMOOTH\e]YT;gradient;off\e\\\n'
printf '\e]YT;gradient;33;31;cycle:on;speed:1.5\e\\animated\e]YT;gradient;off\e\\\n'

# Real images, GPU-sampled (block, or inline inside a line of text)
printf '\e]YT;img;path:cat.png;cols:20\e\\\n'
printf 'icon \e]YT;img;path:logo.png;cols:2;inline:on\e\\ in a sentence\n'

# Video, decoded on a worker thread and streamed straight to the GPU. While it
# plays: space pauses/resumes (a pause glyph shows), r restarts, . steps one
# frame while paused, ←/→ seek ±5s, 0–9 jump to 0–90%, m mutes, f toggles
# fullscreen, Esc leaves fullscreen (or quits when it isn't), q quits. Click
# the scrubber to seek; hovering it shows the time and a thumbnail of that frame.
# YT;vid;del also stops it.
printf '\e]YT;vid;path:movie.mp4;cols:60;rows:34;loop:on\e\\\n'

# Zones: styled rectangles the GPU draws under (or over) the text.
printf '\e]YT;zone;create;id:1;x:2;y:1;w:24;h:3;radius:8;bg:#3366ff\e\\\n'
printf '\e]YT;zone;delete;id:1\e\\\n'
```

Gradient options: any number of colour stops (`#rrggbb`, names, or SGR codes),
`angle:`, `cycle:on`, `speed:`, `target:fg|bg`. Ended by `YT;gradient;off` or a
plain `ESC[0m`.

Image options: `path:` or `data:` (base64), `cols`/`rows`, `w`/`h` (cells or
`px`), `fit:contain|fill`, `inline:on`, and `id:` (for replace / `del`).

Video options: `path:`, `cols`/`rows` (a bounding box, default half the screen;
the reserved cells aspect-fit the clip), `loop:on`, `mute:on`, `fullscreen:on`,
and `id:` (for replace / `del`). Decoding, timing, audio, and resizing run on a
worker thread ([`yoterm-vids`](yoterm_vids/)); frames are handed to the
renderer directly — no per-frame encode or escape-sequence round-trip. Sound
follows the picture through Qt multimedia. Playback needs PyAV; see
Requirements.

Zone commands: `create`, `update` (a patch — only named fields change), `move`,
and `delete` (`delete;id:*` removes every zone on the current screen). Geometry is in cells (`x`, `y`,
`w`, `h`); `y` is anchored to an absolute line so the zone scrolls with its
text. Style: `bg`, `gradient` (comma-separated stops, plus `angle`), `radius`,
`border` / `border_w`, `shadow`, `opacity`, `z`, and `clip:on`. Text sits at
z 0, so a default zone is a background and `z:1` covers the glyphs. The full
design is in [`docs/zones.md`](docs/zones.md).

Run the demo inside YoTerm to see them all:

```
python yt_seq_tests.py
```

<table>
<tr>
<td valign="top" align="center">
<img src="docs/images/gradients.png" alt="Smooth GPU text gradients in YoTerm, including a vertical ramp and a diagonal ramp">
</td>
<td valign="top" align="center">
<img src="docs/images/images.png" alt="A real photo in YoTerm, plus the same photo inline in a sentence">
</td>
<td valign="top" align="center">
<img src="docs/images/video.png" alt="A video paused inside YoTerm, with the scrubber and a hover preview">
</td>
<td valign="top" align="center">
<img src="docs/images/zones.png" alt="YoTerm zones: a rounded button, an overlay, gradient cards, and shadows">
</td>
</tr>
<tr>
<td valign="top"><sub><b>Gradients</b> — Real GPU Gradients, not ANSI. Angles, cycles, and more</sub></td>
<td valign="top"><sub><b>Images</b> — Real GPU images, with inline.</sub></td>
<td valign="top"><sub><b>Videos</b> — GPU Videos, with seeking, pausing, resuming, all rendered as an image each frame.</sub></td>
<td valign="top"><sub><b>Zones</b> — GPU Zones with clipping, smooth gradients, rounded corners, and shadows.</sub></td>
</tr>
</table>

## Architecture

```
keyboard ─▶ PySide6 widget (app.py) ─▶ ConPTY (pywinpty) ─▶ shell
                                                     │
shell output ─▶ reader thread ─▶ queue ─▶ Terminal.write()  (term.py: the parser
                                                              + screen model)
                                              │
                                              ▼
                          ModernGL renderer (renderer.py: instanced glyph quads,
                          gradient batch, zone quads, image quads, video overlay,
                          cursor)
```

| File | Role |
|------|------|
| `app.py` | Qt application shell, tabs, PTY, input, and video playback. **Entry point.** |
| `renderer.py` | ModernGL renderer: glyphs, cursor, gradients, zones, images, video overlay. |
| `term.py` | The terminal model: ANSI/VT parser, screen buffer, scrollback. |
| `tools.py` | Glyph atlas, font rasterization, geometry builder, palette. |
| `config.py` | Settings (`~/.yoterm_config.py`) as an editable dataclass. |
| `ytseq.py` | `YT;gradient` parsing and colour ramp math. |
| `ytimg.py` | `YT;img` decode (Pillow), cell-sizing, and video box aspect-fit. |
| `ytzone.py` | `YT;zone` model and styling. Shell-agnostic. |
| `ansi.py` | Self-checking VT100/VT220 conformance suite. |
| `yt_seq_tests.py` | Visual demo of the `YT` gradient, image, video, and zone sequences. |
| `yoterm_vids/` | Decode, pacing, resize, audio, and the `yoterm-vids` CLI. |
| `fonts/` | Bundled JetBrains Mono (regular / bold / italic / bold-italic). |
| `docs/zones.md` | Zone protocol and how the GPU draws them. |
| `app_glfw.py` | Experimental GLFW + Dear ImGui shell (see below). |

## Requirements

- **Windows** (uses ConPTY via `pywinpty`, and reads the registry `PATH`)
- **Python 3.11+**
- A GPU/driver with OpenGL 3.3

```
pip install -r requirements.txt
```

Native video (`YT;vid`) decodes with PyAV through the in-tree `yoterm_vids`
package, which is not part of that list:

```
pip install -e yoterm_vids
```

Without it the terminal still runs; a `YT;vid` sequence reserves its box and
then reports that the video engine is unavailable. Audio itself uses Qt
multimedia, already pulled in by PySide6.

## Running

```
python app.py
```

Shortcuts: `Ctrl+,` settings · `Ctrl+=` / `Ctrl+-` / `Ctrl+0` font zoom ·
`Ctrl+Shift+C` / `Ctrl+Shift+V` copy/paste · `Ctrl+C` copies when text is
selected, otherwise interrupts · `Ctrl+Shift+T` / `Ctrl+Shift+W` new/close tab ·
`Ctrl+Tab` / `Ctrl+Shift+Tab` cycle tabs · `Ctrl+1`–`Ctrl+9` pick a tab.

![YoTerm settings dialog](docs/images/settings.png)

## Conformance

`ansi.py` is a real test suite, not a screenshot script: it drives the terminal
and reads back the cursor position / mode replies to *assert* behaviour.

```
python ansi.py            # automatic checks, then the visual suite
python ansi.py --auto     # just the automatic checks
```

A few LF-related checks report `skip` inside a Windows console, which rewrites
`LF`→`CRLF` before the terminal ever sees it — that's a property of the console,
not of YoTerm, so the suite is honest about it rather than pretending to pass.

## Experimental GLFW build (`app_glfw.py`)

`app_glfw.py` is a prototype shell that replaces PySide6 (a ~370 MB dependency)
with **GLFW + Dear ImGui** (a few MB). It drives the same `term.py` model and
draws glyphs, tabs, the menu, settings, gradients, and images with its own
ModernGL passes. The old "text vanishes when you maximize" bug is handled by
re-detecting the framebuffer every frame. Zones, native video, and text
selection live only in the Qt build (`app.py` / `renderer.py`), so this still
isn't the shipping build. Shrinking the footprint is a goal for later.
It needs `pip install glfw pyimgui PyOpenGL`.

## Screenshots

The pictures above are grabs of this window, not mock-ups. Regenerate them
after a UI change with:

```
python scripts/update_screenshots.py
```

The script launches `app.py` and runs the `yt_seq_tests.py` demos inside it,
then writes `docs/images/`. With no display (or a display without GLX) it
starts Xvfb. On Windows the shell is ConPTY. `pywinpty` does not exist on
other hosts, so there the script opens a POSIX pty with the same calls and
runs the unchanged Qt window and GPU renderer. The glyph atlas needs
`fonttools`, and the video shot needs PyAV (`av`).
