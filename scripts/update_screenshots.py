#!/usr/bin/env python3
"""Regenerate the screenshots under docs/images/ from a live YoTerm window.

The pictures are grabs of the real Qt window and the real ModernGL renderer
(``app.py``), fed by the same ``yt_seq_tests.py`` demos the README tells you
to run. Nothing here draws a mock-up.

    python scripts/update_screenshots.py              # every image
    python scripts/update_screenshots.py --only zones # one scene
    python scripts/update_screenshots.py --scene hero # (internal) emit a scene

Headless: if ``DISPLAY`` is unset, or it has no GLX, the script starts Xvfb.
Software OpenGL (llvmpipe) is used when the machine has no DRM device.

Windows runs the shell through ConPTY (``pywinpty``), which is what YoTerm
ships with. That module is Windows-only, so on any other host the script
installs a small POSIX ``PtyProcess`` with the same calls ``app.py`` makes
and launches bash in place of ``cmd.exe``. Output newlines are normalised to
CRLF on the way in — the Windows console does that rewrite before YoTerm's
parser ever sees the bytes (see the conformance note in the README), and a
POSIX pty does not always do it. The application code is not modified.
"""

from __future__ import annotations

import argparse
import errno
import os
import shlex
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
OUT_DIR = ROOT / "docs" / "images"
SHOT_DIR = Path(os.environ.get("YOTERM_SHOT_DIR", "/tmp/yoterm-shots"))

# A hair under the default 24px so a whole demo section fits a window that
# still reads as the app. The setting is YoTerm's own font_size; it is applied
# in memory only and never written to ~/.yoterm_config.py.
FONT_PX = 18
WIN_W, WIN_H = 1680, 1040

SCENES = ("hero", "gradients", "images", "video", "zones", "clipping")


# ---------------------------------------------------------------- scene mode
# Run *inside* the YoTerm PTY. Prints the real demo sequences, then touches a
# ready-file and holds the frame so the parent can grab it.


def _ready(name: str) -> None:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    (SHOT_DIR / f"{name}.ready").write_text(name, encoding="utf-8")


def _reset_and_hold(draw) -> None:
    """Clear the screen the way ``reset`` does, draw, then hold the frame."""
    # Imported lazily so ``--help`` works without the demo's console helpers,
    # and so a scene process never imports the GUI.
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import yt_seq_tests as demo

    demo.FAST = True
    demo.out("\x1bc")  # RIS: drop leftover images, zones, and the typed command
    draw(demo)
    _ready(draw.__name__.removeprefix("scene_"))
    time.sleep(600)


def scene_hero(demo) -> None:
    """One screen of the three things a cell terminal can't do."""
    cat = str(ROOT / "cat.png")
    demo.out(
        f"{demo.ESC}[1mYoTerm{demo.ESC}[0m  — gradients, images, and zones, "
        "drawn on the GPU\n\n"
    )
    demo.out(
        "  "
        + demo.gtext("colour changes inside each glyph, not per cell", 33, 31)
        + "\n"
    )
    demo.out(
        "  "
        + demo.gtext("#00aaff  ->  #ff00aa", "#00aaff", "#ff00aa")
        + "\n"
    )
    demo.out(
        "  "
        + demo.gtext(
            "red -> orange -> yellow -> lime", "red", "orange", "yellow", "lime"
        )
        + "\n\n"
    )
    demo.out(
        "  a real photo, and the same file "
        + demo.yt(f"img;path:{cat};cols:2;inline:on")
        + " inline in the sentence\n"
    )
    demo.out(demo.yt(f"img;path:{cat};cols:28") + "\n")
    demo.out("\n")
    demo.out("          Install Package\n")
    demo.out("\n")
    pos = demo.cursor_pos()
    if pos is not None:
        top = pos[0] - 1 - 3
        demo.out(
            demo.yt(
                f"zone;create;id:1;x:8;y:{top};w:24;h:3;radius:10;"
                "bg:#3366ff;border:#88bbff;border_w:2"
            )
        )


def scene_gradients(demo) -> None:
    demo.demo_gradient_basics()
    demo.demo_gradient_inline()
    demo.demo_gradient_angles()
    demo.demo_gradient_cycle()


def scene_images(demo) -> None:
    demo.demo_images()


def scene_video(demo) -> None:
    # demo_video already waits long enough for a frame to be on screen, and
    # it deliberately leaves the clip playing.
    demo.demo_video()


def scene_zones(demo) -> None:
    demo.demo_zones()
    demo.demo_zone_gradients()
    demo.demo_zone_shadows()


def scene_clipping(demo) -> None:
    demo.demo_zone_clipping()


_SCENE_FUNCS = {
    "hero": scene_hero,
    "gradients": scene_gradients,
    "images": scene_images,
    "video": scene_video,
    "zones": scene_zones,
    "clipping": scene_clipping,
}


def run_scene(name: str) -> int:
    func = _SCENE_FUNCS.get(name)
    if func is None:
        sys.stderr.write(f"unknown scene {name!r}\n")
        return 2
    _reset_and_hold(func)
    return 0


# ---------------------------------------------------------------- PTY stand-in
# Same surface app.py uses from pywinpty. Only installed when ``winpty`` cannot
# be imported, i.e. everywhere except Windows.


class _PosixPty:
    """A ``winpty.PtyProcess`` built on a POSIX pty.

    ``read`` returns ``str`` and ``write`` accepts ``str``, matching pywinpty.
    Bare LFs become CRLF so the byte stream matches what YoTerm receives from
    the Windows console.
    """

    def __init__(self, pid: int, fd: int):
        self.pid = pid
        self.fd = fd
        self._decoder = __import__("codecs").getincrementaldecoder("utf-8")("replace")
        self._held_cr = False
        self._dead = False

    @classmethod
    def spawn(cls, argv, dimensions=(24, 80), env=None, cwd=None):
        import fcntl
        import pty
        import termios

        argv = list(argv)
        rows, cols = dimensions
        command = argv
        exe = os.path.basename(argv[0]).lower() if argv else ""
        if exe in {"cmd.exe", "powershell.exe", "pwsh.exe"} and not os.path.exists(
            argv[0]
        ):
            # YoTerm's settings name a Windows shell. On a POSIX host that
            # binary does not exist; bash is the live shell the window drives.
            command = ["/bin/bash", "--noprofile", "--norc"]

        pid, fd = pty.fork()
        if pid == 0:
            try:
                if env:
                    os.environ.clear()
                    os.environ.update(
                        {k: v for k, v in env.items() if isinstance(v, str)}
                    )
                os.environ.setdefault("TERM", "xterm-256color")
                # A normal shell prompt that also names the tab (OSC 0), the
                # same way an interactive bash does from .bashrc.
                os.environ["PS1"] = r"\[\e]0;bash\a\]yo@yoterm:\w$ "
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                if cwd:
                    os.chdir(cwd)
                os.execvpe(command[0], command, os.environ)
            except Exception as exc:
                os.write(2, f"pty spawn failed: {exc}\n".encode())
                os._exit(127)
            os._exit(127)

        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        return cls(pid, fd)

    def _crlf(self, text: str) -> str:
        out = []
        prev_cr = self._held_cr
        self._held_cr = False
        for ch in text:
            if ch == "\n" and not prev_cr:
                out.append("\r")
            out.append(ch)
            prev_cr = ch == "\r"
        if prev_cr:
            # Might be the first half of a CRLF split across reads.
            if out and out[-1] == "\r":
                out.pop()
                self._held_cr = True
        return "".join(out)

    def _flush_held(self) -> str:
        if self._held_cr:
            self._held_cr = False
            return "\r"
        return ""

    def read(self, length: int = 1024) -> str:
        while True:
            try:
                data = os.read(self.fd, length)
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    continue
                if exc.errno == errno.EIO:
                    tail = self._flush_held()
                    if tail:
                        return tail
                    raise EOFError from exc
                raise
            if not data:
                tail = self._flush_held()
                if tail:
                    return tail
                raise EOFError
            text = self._crlf(self._decoder.decode(data))
            if text:
                return text

    def write(self, data) -> int:
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        return os.write(self.fd, data)

    def setwinsize(self, rows: int, cols: int) -> None:
        import fcntl
        import termios

        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def isalive(self) -> bool:
        if self._dead:
            return False
        try:
            pid, _status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            self._dead = True
            return False
        if pid == 0:
            return True
        self._dead = True
        return False

    def terminate(self, force: bool = True) -> None:
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.kill(self.pid, sig)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        self._dead = True
        try:
            os.close(self.fd)
        except OSError:
            pass


def install_pty_shim() -> str:
    """Import the real ``winpty`` on Windows; otherwise provide ``_PosixPty``."""
    try:
        import winpty  # noqa: F401

        return "conpty"
    except ImportError:
        pass
    import types

    module = types.ModuleType("winpty")
    module.PtyProcess = _PosixPty
    sys.modules["winpty"] = module
    return "posix-pty"


# ---------------------------------------------------------------- display


def _glx_works(display: str) -> bool:
    env = dict(os.environ)
    env["DISPLAY"] = display
    try:
        proc = subprocess.run(
            ["glxinfo", "-B"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and "OpenGL" in proc.stdout


def ensure_display() -> subprocess.Popen | None:
    """Use an existing GLX display, or start Xvfb and point DISPLAY at it."""
    current = os.environ.get("DISPLAY")
    if current and _glx_works(current):
        return None
    for n in range(20, 40):
        display = f":{n}"
        if _glx_works(display):
            os.environ["DISPLAY"] = display
            return None
    display = ":21"
    proc = subprocess.Popen(
        [
            "Xvfb",
            display,
            "-screen",
            "0",
            "1920x1200x24",
            "+extension",
            "GLX",
            "+render",
            "-noreset",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 8
    while time.time() < deadline:
        if _glx_works(display):
            os.environ["DISPLAY"] = display
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    raise SystemExit("could not start an Xvfb with GLX; screenshots need a display")


# ---------------------------------------------------------------- capture


def _qimage_to_pil(image):
    from PIL import Image

    image = image.convertToFormat(image.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    stride = image.bytesPerLine()
    raw = bytes(image.constBits())
    return Image.frombuffer("RGBA", (width, height), raw, "raw", "RGBA", stride, 1)


def _capture(window, widget):
    """Client-area grab with the GL framebuffer pasted over the terminal.

    ``QWidget.grab`` reliably gets the Qt tab strip. ``grabFramebuffer`` is
    the ModernGL surface, which a plain window grab sometimes records as black.
    """
    from PySide6 import QtCore, QtGui

    base = window.grab().toImage()
    fb = widget.grabFramebuffer()
    if fb is not None and not fb.isNull() and fb.width() > 1:
        pos = widget.mapTo(window, QtCore.QPoint(0, 0))
        painter = QtGui.QPainter(base)
        painter.drawImage(QtCore.QRect(pos, widget.size()), fb)
        painter.end()
    return base


# The terminal clears to this (renderer.BG_COLOR). Rows below the last glyph,
# image, or zone are the empty window, and the README reads better without
# a tall blank band under a short scene.
_BG = (15, 15, 20)


def _trim_bottom(pil, pad: int = 48):
    rgb = pil.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    last = None
    for y in range(height - 1, -1, -1):
        for x in range(0, width, 6):
            red, green, blue = pixels[x, y]
            if (
                abs(red - _BG[0]) + abs(green - _BG[1]) + abs(blue - _BG[2])
                > 16
            ):
                last = y
                break
        if last is not None:
            break
    if last is None:
        return pil
    bottom = min(height, max(last + pad, 80))
    if height - bottom < 20:
        return pil
    return pil.crop((0, 0, width, bottom))


def _save_png(image, path: Path, trim: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pil = _qimage_to_pil(image)
    if trim:
        pil = _trim_bottom(pil)
    pil.save(path, "PNG", optimize=True)
    subprocess.run(
        ["optipng", "-o2", "-quiet", str(path)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _save_gif(images, path: Path, frame_ms: int = 120) -> None:
    from PIL import Image

    pils = [_trim_bottom(_qimage_to_pil(image).convert("RGB")) for image in images]
    # One crop for every frame, taken from the tallest, so the picture doesn't jump.
    height = max(frame.height for frame in pils)
    width = pils[0].width
    frames = []
    for pil in pils:
        if pil.height != height:
            canvas = Image.new("RGB", (width, height), _BG)
            canvas.paste(pil, (0, 0))
            pil = canvas
        target_w = 960
        target_h = max(1, round(pil.height * target_w / pil.width))
        pil = pil.resize((target_w, target_h), Image.Resampling.LANCZOS)
        frames.append(pil.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))
    path.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        path,
        save_all=True,
        append_images=frames[1:],
        duration=frame_ms,
        loop=0,
        optimize=True,
        disposal=2,
    )


def _screen_text(term) -> str:
    lines = []
    for row in term.screen:
        lines.append("".join(c.char for c in row if c.width != 0).rstrip())
    return "\n".join(lines).rstrip()


def _prompt_ready(term) -> bool:
    text = _screen_text(term)
    return "yo@yoterm:" in text or text.endswith("$") or text.endswith(">")


def _pump(seconds: float) -> None:
    from PySide6 import QtWidgets

    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)


def _wait_until(predicate, timeout: float) -> bool:
    from PySide6 import QtWidgets

    deadline = time.time() + timeout
    while time.time() < deadline:
        QtWidgets.QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _scroll_to(widget, needle: str) -> None:
    term = widget.term
    rows = term.scrollback + term.screen
    for index, row in enumerate(rows):
        text = "".join(c.char for c in row if c.width != 0)
        if needle in text:
            term.scroll_offset = max(0, len(term.scrollback) - index)
            widget._invalidate()
            return


def _settle(widget) -> None:
    """A just-typed caret stays solid, which is what a still should show."""
    widget._cursor_active = time.monotonic()
    widget._invalidate()
    _pump(0.25)


def _interrupt(widget) -> None:
    widget._quit_videos()
    if widget.pty is not None and widget.pty.isalive():
        widget.pty.write("\x03")
    _wait_until(lambda: widget.term is not None and _prompt_ready(widget.term), 6)


def _launch(widget, scene: str) -> bool:
    ready = SHOT_DIR / f"{scene}.ready"
    ready.unlink(missing_ok=True)
    cmd = (
        f"{shlex.quote(sys.executable)} {shlex.quote(str(SCRIPT))} --scene {scene}\r"
    )
    widget.pty.write(cmd)
    ok = _wait_until(ready.exists, 60)
    if not ok:
        sys.stderr.write(f"\n--- screen while waiting for {scene} ---\n")
        sys.stderr.write(_screen_text(widget.term) + "\n")
    return ok


def _hover_video(widget) -> None:
    """Move onto the scrubber and pause, through the widget's own handlers."""
    from PySide6 import QtCore, QtGui
    from PySide6.QtCore import Qt

    _pump(0.3)
    boxes = widget._video_boxes_px()
    if not boxes:
        return
    _vid, left, top, right, bottom = boxes[0]
    track_l, track_r, _tw, track_y, _th = widget._scrubber_geom(
        left, top, right, bottom
    )
    # A point along the bar, so the hover trail and preview thumbnail appear.
    # The handler wants a widget-local position, which this geometry already is.
    x = track_l + (track_r - track_l) * 0.72
    widget._update_video_hover(QtCore.QPointF(x, track_y))
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    widget.keyPressEvent(event)
    _pump(0.9)  # let the scrub-preview frame decode


def capture(only: set[str] | None) -> int:
    if not os.path.exists("/dev/dri"):
        os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "0")
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
    os.environ.setdefault("QT_SCALE_FACTOR", "1")

    xvfb = ensure_display()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["YOTERM_SHOT_DIR"] = str(SHOT_DIR)
    os.environ.setdefault("TERM", "xterm-256color")

    backend = install_pty_shim()
    print(f"pty backend: {backend}", flush=True)
    print(f"display: {os.environ.get('DISPLAY')}", flush=True)

    import config as config_module
    from PySide6 import QtGui, QtWidgets
    from PySide6.QtGui import QSurfaceFormat

    import app as yoterm

    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)

    yoterm.CONFIG, problem = config_module.load()
    if problem:
        print(f"settings warning (defaults used): {problem}", flush=True)
    # Remember the configured size so the settings dialog shows it, not the
    # smaller size used below just to fit a demo section in the window.
    configured_font = yoterm.CONFIG.font_size
    yoterm.CONFIG.font_size = FONT_PX

    qt_app = QtWidgets.QApplication(["YoTerm"])
    qt_app.setApplicationName("YoTerm")
    window = yoterm.MainWindow()
    window.resize(WIN_W, WIN_H)
    window.move(0, 0)
    window.show()

    def widget():
        return window.current()

    if not _wait_until(lambda: widget() is not None and widget().term is not None, 20):
        print("the terminal widget never finished GL init", file=sys.stderr)
        return 1
    if not _wait_until(lambda: widget().pty is not None and _prompt_ready(widget().term), 15):
        sys.stderr.write(_screen_text(widget().term) + "\n")
        print("the shell inside YoTerm never came up", file=sys.stderr)
        return 1

    print(
        f"grid: {widget().term.width}x{widget().term.height} "
        f"cell {widget().cell_w}x{widget().cell_h}",
        flush=True,
    )

    wanted = set(only) if only else set(SCENES) | {"settings"}
    written: list[Path] = []
    failures: list[str] = []

    def grab(name: str, needle: str | None = None) -> None:
        if needle:
            _scroll_to(widget(), needle)
        _settle(widget())
        path = OUT_DIR / f"{name}.png"
        _save_png(_capture(window, widget()), path)
        written.append(path)
        print(f"wrote {path.relative_to(ROOT)}", flush=True)

    try:
        order = [name for name in SCENES if name in wanted]
        for index, scene in enumerate(order):
            if index:
                _interrupt(widget())
            print(f"scene {scene}", flush=True)
            if not _launch(widget(), scene):
                failures.append(scene)
                _save_png(_capture(window, widget()), OUT_DIR / f"{scene}-failed.png")
                continue
            if scene == "video":
                frames = []
                end = time.time() + 1.5
                while time.time() < end and len(frames) < 12:
                    frames.append(_capture(window, widget()))
                    _pump(0.12)
                if len(frames) >= 2 and widget()._videos:
                    gif = OUT_DIR / "video.gif"
                    _save_gif(frames, gif)
                    written.append(gif)
                    print(f"wrote {gif.relative_to(ROOT)}", flush=True)
                _hover_video(widget())
            heading = {
                "gradients": "Static gradients",
                "images": "Images (YT;img)",
                "video": "Video (YT;vid)",
                "zones": "Zones (YT;zone)",
                "clipping": "Zone clipping",
            }.get(scene)
            grab(scene if scene != "hero" else "window", heading)

        if "settings" in wanted:
            _interrupt(widget())
            yoterm.CONFIG.font_size = configured_font
            dialog = yoterm.SettingsDialog(yoterm.CONFIG, window)
            dialog.show()
            dialog.raise_()
            _pump(0.4)
            path = OUT_DIR / "settings.png"
            _save_png(dialog.grab().toImage(), path, trim=False)
            written.append(path)
            print(f"wrote {path.relative_to(ROOT)}", flush=True)
            dialog.close()
    finally:
        try:
            widget().shutdown()
        except Exception:
            pass
        window.close()
        qt_app.quit()
        if xvfb is not None and xvfb.poll() is None:
            xvfb.send_signal(signal.SIGTERM)

    if failures:
        print("failed scenes: " + ", ".join(failures), file=sys.stderr)
        return 1
    if not written:
        print("no screenshots were written", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scene",
        choices=SCENES,
        help="internal: print one demo into the terminal and hold it",
    )
    parser.add_argument(
        "--only",
        action="append",
        choices=[*SCENES, "settings"],
        help="capture just this scene (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.scene:
        return run_scene(args.scene)
    return capture(set(args.only) if args.only else None)


if __name__ == "__main__":
    sys.exit(main())
