"""Runs KiCad's own raytracer through kicad-cli. Only crop_image needs wx."""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

SIZES = [
    ("Full HD  1920 x 1080", 1920, 1080),
    ("4K  3840 x 2160", 3840, 2160),
    ("8K  7680 x 4320", 7680, 4320),
    ("Square 720p  720 x 720", 720, 720),
    ("Square 1080p  1080 x 1080", 1080, 1080),
    ("Square  2048 x 2048", 2048, 2048),
    ("Square  4096 x 4096", 4096, 4096),
    ("Portrait  2160 x 3840", 2160, 3840),
]
MIN_SIZE, MAX_SIZE = 64, 8192

# name: (side, rotate x, rotate z)
CAMERAS = {
    "Isometric": ("top", -45, 45),
    "Isometric, other corner": ("top", -45, -45),
    "Top": ("top", 0, 0),
    "Top, tilted": ("top", -35, 0),
    "Low hero shot": ("top", -65, 30),
    "Bottom": ("bottom", 0, 0),
    "Bottom, tilted": ("bottom", -35, 0),
}

# Each light is (brightness 0-100, "#rrggbb").
LIGHTING = {
    "Studio soft": {"top": (35, "#ffffff"), "side": (45, "#ffffff"),
                    "camera": (10, "#ffffff"), "bottom": (15, "#ffffff"), "elevation": 55},
    "Dramatic": {"top": (5, "#ffffff"), "side": (70, "#ffffff"),
                 "camera": (0, "#ffffff"), "bottom": (0, "#ffffff"), "elevation": 20},
    "Warm": {"top": (30, "#ffe0b8"), "side": (50, "#ffc890"),
             "camera": (8, "#ffffff"), "bottom": (10, "#ffd0a0"), "elevation": 40},
    "Cool": {"top": (30, "#d0e4ff"), "side": (50, "#a8ccff"),
             "camera": (8, "#ffffff"), "bottom": (10, "#b0d0ff"), "elevation": 45},
    "Flat": {"top": (60, "#ffffff"), "side": (20, "#ffffff"),
             "camera": (25, "#ffffff"), "bottom": (20, "#ffffff"), "elevation": 75},
}

DEFAULTS = {
    "width": 3840, "height": 2160, "quality": "fast", "background": "transparent",
    "side": "top", "rotate_x": -45, "rotate_z": 45, "zoom": 65, "pan_x": 0, "pan_y": 0,
    "perspective": True, "floor": False, "stackup_colors": False,
    "preview_quality": "live", "both_sides": False,
    "lights": LIGHTING["Studio soft"],
}

# Values allowed for the settings that are a choice.
CHOICES = {
    "quality": ("fast", "high", "basic", "user"), "background": ("transparent", "opaque"),
    "side": ("top", "bottom"), "preview_quality": ("live", "fast", "basic", "image"),
}


# The "fast" quality: every effect of KiCad's "high", with fewer rays, and the floor
# only when asked for. At 4K "high" spends about three quarters of its time on the floor.
FAST = {
    "raytrace_anti_aliasing": True, "raytrace_shadows": True, "raytrace_reflections": True,
    "raytrace_refractions": True, "raytrace_post_processing": True,
    "raytrace_procedural_textures": True, "raytrace_backfloor": False,
    "raytrace_nrsamples_shadows": 3, "raytrace_nrsamples_reflections": 1,
    "raytrace_nrsamples_refractions": 1, "raytrace_recursivelevel_reflections": 1,
    "raytrace_recursivelevel_refractions": 2,
}
# "high" without the floor. KiCad's own "high" cannot turn the floor off.
HIGH = dict(FAST, raytrace_nrsamples_shadows=5, raytrace_nrsamples_reflections=3,
            raytrace_nrsamples_refractions=3, raytrace_recursivelevel_reflections=3,
            raytrace_recursivelevel_refractions=7)


class RenderError(Exception):
    pass


class Cancelled(Exception):
    pass


def defaults():
    return json.loads(json.dumps(DEFAULTS))


def settings_path():
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
    elif os.name == "nt":
        base = os.environ.get("APPDATA", home)
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
    return os.path.join(base, "kicad-studio-render", "settings.json")


def check_settings(s):
    """Raise ValueError for values that the window or kicad-cli cannot use."""
    lights = s["lights"]
    numbers = [lights["elevation"]] + [lights[key][0] for key in ("top", "side", "camera", "bottom")]
    for key, default in DEFAULTS.items():
        if key in CHOICES:
            if s[key] not in CHOICES[key]:
                raise ValueError("bad %s: %r" % (key, s[key]))
        elif isinstance(default, bool):
            if not isinstance(s[key], bool):
                raise ValueError("bad %s: %r" % (key, s[key]))
        elif key != "lights":
            numbers.append(s[key])
    if not all(type(n) in (int, float) and math.isfinite(n) for n in numbers):
        raise ValueError("bad number")
    if type(s["width"]) is not int or type(s["height"]) is not int:
        raise ValueError("bad size")
    build_args(s, "b.kicad_pcb", "o.png")  # checks the size limits and the colours


def load_settings(path=None):
    result = defaults()
    try:
        with open(path or settings_path(), encoding="utf-8") as f:
            saved = json.load(f)
        merged = dict(result, **{k: v for k, v in saved.items() if k in result})
        merged["lights"] = dict(result["lights"], **merged["lights"])
        check_settings(merged)
        return merged
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return result


def save_settings(settings, path=None):
    path = path or settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)


def find_cli():
    names = []
    if sys.platform == "darwin":
        # Prefer the copy inside the KiCad that is running this plugin.
        for exe in (sys.executable or "", os.__file__):
            head, sep, _ = exe.partition("KiCad.app/")
            if sep:
                names.append(head + "KiCad.app/Contents/MacOS/kicad-cli")
        names.append("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
    elif os.name == "nt":
        names.append(os.path.join(os.path.dirname(sys.executable), "kicad-cli.exe"))
    for name in names:
        if os.path.isfile(name):
            return name
    found = shutil.which("kicad-cli")
    if not found:
        raise RenderError("kicad-cli was not found. Studio Render needs KiCad 9 or newer.")
    return found


def private_config(source, folder):
    """Copy KiCad's settings and return the environment that makes kicad-cli use the copy.

    kicad-cli rewrites its settings files on exit, which must not happen to the
    real ones while KiCad is open.
    """
    version = os.path.basename(os.path.normpath(source))
    shutil.copytree(source, os.path.join(folder, version))
    return dict(os.environ, KICAD_CONFIG_HOME=folder)


def viewer_config(source, folder, render, floor=False):
    """Like private_config, with the 3D viewer set up with render (FAST or HIGH).

    The floor is set here because kicad-cli ignores --floor with --quality user.
    """
    env = private_config(source, folder)
    path = os.path.join(folder, os.path.basename(os.path.normpath(source)), "3d_viewer.json")
    try:
        with open(path, encoding="utf-8") as f:
            viewer = json.load(f)
        viewer["render"].update(render, raytrace_backfloor=floor)
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        viewer = {"render": dict(render, raytrace_backfloor=floor)}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(viewer, f)
    return env


def light_value(light):
    level, colour = light
    level = min(100, max(0, float(level))) / 100
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
        raise ValueError("bad colour: %r" % (colour,))
    return ",".join("%.3f" % (int(colour[i:i + 2], 16) / 255 * level) for i in (1, 3, 5))


def preview_size(width, height, box_w, box_h):
    scale = min(box_w / width, box_h / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def returned_size(asked):
    """The size kicad-cli really returns: whole steps of 28 pixels, rounded up to 8 (measured)."""
    return -(-((asked - 9) // 28 * 28) // 8) * 8


def padded(width, height):
    """Size to request so that the exact size can be cropped out, and the scale used.

    KiCad fits the view to the height asked for and then cuts the edges off.
    One spare step covers KiCad versions that may round differently.
    """
    ask_w, ask_h = (28 * (math.ceil(v / 28) + 1) + 9 for v in (width, height))
    return ask_w, ask_h, ask_h / height


def crop_image(source, output, width, height):
    """Save the centre width x height of source as output (PNG or JPEG)."""
    import wx

    image = wx.Image(source)
    left, top = (image.Width - width) // 2, (image.Height - height) // 2
    if not image.IsOk() or left < 0 or top < 0:
        raise RenderError("KiCad returned an unexpected picture size.")
    image = image.GetSubImage(wx.Rect(left, top, width, height))
    image.SetOption(wx.IMAGE_OPTION_QUALITY, 95)
    jpeg = output.lower().endswith((".jpg", ".jpeg"))
    if not image.SaveFile(output, wx.BITMAP_TYPE_JPEG if jpeg else wx.BITMAP_TYPE_PNG):
        raise RenderError("Could not save " + output)


def flipped(s):
    """Settings for the same view of the other side of the board.

    The turn is reversed: KiCad turns the board before it flips it over, so the same
    number would lean the other way in the picture.
    """
    return dict(s, side="top" if s["side"] == "bottom" else "bottom", rotate_z=-s["rotate_z"])


def other_side(s, output):
    """Settings and file name for the other side of the board."""
    other = flipped(s)
    root, ext = os.path.splitext(output)
    return other, "%s-%s%s" % (root, "back" if other["side"] == "bottom" else "front", ext)


def uses_viewer_config(s, quality=None):
    """Whether this render needs an environment from viewer_config."""
    quality = quality or s["quality"]
    return quality == "fast" or (quality == "high" and not s["floor"])


def build_args(s, board, output, size=None, quality=None):
    """Arguments after 'kicad-cli'."""
    width, height = size or (s["width"], s["height"])
    width, height = int(width), int(height)
    if size is None and not (MIN_SIZE <= width <= MAX_SIZE and MIN_SIZE <= height <= MAX_SIZE):
        raise ValueError("Size must be between %d and %d pixels." % (MIN_SIZE, MAX_SIZE))
    width, height, scale = padded(width, height)
    quality = quality or s["quality"]
    lights = s["lights"]
    # kicad-cli reads a leading "-" as a new option, so angles are sent as 0-359.
    rotate = "%g,0,%g" % (float(s["rotate_x"]) % 360, float(s["rotate_z"]) % 360)
    args = [
        "pcb", "render", "--output", output,
        "--width", str(width), "--height", str(height),
        "--quality", "user" if uses_viewer_config(s, quality) else quality, "--background", s["background"],
        "--side", s["side"], "--rotate", rotate,
        "--zoom", "%.3f" % (float(s["zoom"]) / 100 / scale),
        "--light-top", light_value(lights["top"]),
        "--light-side", light_value(lights["side"]),
        "--light-camera", light_value(lights["camera"]),
        "--light-bottom", light_value(lights["bottom"]),
        "--light-side-elevation", str(int(lights["elevation"])),
    ]
    pan_x, pan_y = float(s["pan_x"]), float(s["pan_y"])
    if pan_x or pan_y:
        # Quoted inside the value: kicad-cli strips the quotes, and they hide a leading "-".
        args += ["--pan", "'%g,%g,0'" % (pan_x, pan_y)]
    for key, flag in (("perspective", "--perspective"), ("floor", "--floor"),
                      ("stackup_colors", "--use-board-stackup-colors")):
        if s[key]:
            args.append(flag)
    return args + [board]


class Job:
    """One render. run() blocks; cancel() may be called from any thread."""

    def __init__(self, settings, board, output, size=None, quality=None, cli=None, env=None,
                 crop=crop_image):
        self.output = output
        folder = os.path.dirname(os.path.abspath(output))
        ext = os.path.splitext(output)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg"):
            raise ValueError("Save as .png or .jpg.")
        if not os.path.isdir(folder):
            raise RenderError("Folder does not exist: " + folder)
        # Render beside the target and swap at the end, so a failed or cancelled
        # render never damages an existing picture.
        self._work = tempfile.mkdtemp(prefix=".studio-render-", dir=folder)
        self._raw = os.path.join(self._work, "raw.png")
        self._final = os.path.join(self._work, "final" + ext)
        self._size = size or (settings["width"], settings["height"])
        self._crop = crop
        try:
            self._args = [cli or find_cli()] + build_args(settings, board, self._raw, size, quality)
        except Exception:
            shutil.rmtree(self._work, ignore_errors=True)
            raise
        self._env = env
        self._lock = threading.Lock()
        self._process = None
        self._cancelled = False

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._process and self._process.poll() is None:
                self._process.kill()

    def run(self, progress=None):
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
        log = []
        try:
            with self._lock:
                if self._cancelled:
                    raise Cancelled()
                self._process = subprocess.Popen(
                    self._args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", env=self._env, **flags)
            with self._process.stdout as lines:
                for line in lines:
                    log = (log + [line.rstrip()])[-15:]
                    match = re.search(r"Rendering:\s*(\d+)\s*%", line)
                    if match and progress:
                        progress(int(match.group(1)))
            code = self._process.wait()
            if self._cancelled:
                raise Cancelled()
            if code or not os.path.isfile(self._raw):
                raise RenderError("KiCad could not render the board.\n\n" + "\n".join(log[-6:]))
            self._crop(self._raw, self._final, *self._size)
            if self._cancelled:
                raise Cancelled()
            os.replace(self._final, self.output)
            return self.output
        finally:
            shutil.rmtree(self._work, ignore_errors=True)


class MeshExport:
    """Exports the board as a GLB file for gpu.Mesh. run() blocks; cancel() from any thread."""

    def __init__(self, board, output, env=None, cli=None):
        self._args = [cli or find_cli(), "pcb", "export", "glb", "--force", "--include-tracks",
                      "--include-pads", "--include-zones", "--include-silkscreen",
                      "--include-soldermask", "--output", output, board]
        self._env, self._output = env, output
        self._lock = threading.Lock()
        self._process, self._cancelled = None, False

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._process and self._process.poll() is None:
                self._process.kill()

    def run(self, _progress=None):
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
        with self._lock:
            if self._cancelled:
                raise Cancelled()
            self._process = subprocess.Popen(
                self._args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env=self._env, **flags)
        code = self._process.wait()
        if self._cancelled:
            raise Cancelled()
        if code or not os.path.isfile(self._output):
            raise RenderError("KiCad could not export the board in 3D.")
        return self._output
