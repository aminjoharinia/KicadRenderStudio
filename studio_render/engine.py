"""Runs KiCad's own raytracer through kicad-cli, or Blender. Only crop_image needs wx."""
import functools
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

try:
    from . import animation
except ImportError:  # the tests import this file alone
    import animation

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
    "background_colour": "#ffffff",
    "side": "top", "rotate_x": -45, "rotate_z": 45, "zoom": 65, "pan_x": 0, "pan_y": 0,
    "perspective": True, "floor": False, "stackup_colors": False,
    "preview_quality": "live", "both_sides": False, "open_after": True,
    "renderer": "kicad", "turn_size": 640, "turn_frames": 36, "turn_seconds": 4,
    "turn_style": "simple", "turn_zoom": 180,
    "lights": LIGHTING["Studio soft"],
}

# Values allowed for the settings that are a choice.
CHOICES = {
    "quality": ("fast", "high", "basic", "user"), "background": ("transparent", "opaque", "colour"),
    "side": ("top", "bottom"), "preview_quality": ("live", "fast", "basic", "image"),
    "renderer": ("kicad", "blender"), "turn_size": (480, 640, 960, 1280, 1920, 2560, 3840), "turn_frames": (24, 36, 72),
    "turn_style": ("simple", "cinematic"),
}

# What the user's own presets of each kind keep.
PRESET_KEYS = {
    "size": ("width", "height"),
    "camera": ("side", "rotate_x", "rotate_z", "zoom", "pan_x", "pan_y", "perspective"),
    "lights": ("lights",),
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


# How many rays per pixel Blender uses for a still picture. Movies use half.
BLENDER_SAMPLES = {"basic": 48, "fast": 96, "user": 96, "high": 256}
MOVIE_FPS = 24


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
            if type(s[key]) is not type(default) or s[key] not in CHOICES[key]:
                raise ValueError("bad %s: %r" % (key, s[key]))
        elif isinstance(default, bool):
            if not isinstance(s[key], bool):
                raise ValueError("bad %s: %r" % (key, s[key]))
        elif key not in ("lights", "background_colour"):
            numbers.append(s[key])
    if not all(type(n) in (int, float) and math.isfinite(n) for n in numbers):
        raise ValueError("bad number")
    if type(s["width"]) is not int or type(s["height"]) is not int:
        raise ValueError("bad size")
    light_value((0, s["background_colour"]))  # checks the colour
    if not 1 <= s["turn_seconds"] <= 60 or not 100 <= s["turn_zoom"] <= 300:
        raise ValueError("bad turntable")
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


def presets_path():
    return os.path.join(os.path.dirname(settings_path()), "presets.json")


def preset_value(kind, s):
    """What a preset of this kind keeps from s, in the form it has in the file."""
    value = {key: s[key] for key in PRESET_KEYS[kind]}
    if kind == "camera":  # drags give fractions, which the controls round away later
        value = {k: round(v) if type(v) is float else v for k, v in value.items()}
    return json.loads(json.dumps(value))


def load_presets(path=None):
    """{kind: {name: value}}, without the entries that cannot be used."""
    result = {kind: {} for kind in PRESET_KEYS}
    try:
        with open(path or presets_path(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return result
    for kind, found in result.items():
        entries = saved.get(kind) if isinstance(saved, dict) else None
        for name, value in entries.items() if isinstance(entries, dict) else ():
            try:
                merged = dict(defaults(), **{key: value[key] for key in PRESET_KEYS[kind]})
                check_settings(merged)
                found[name] = preset_value(kind, merged)
            except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                pass
    return result


def change_preset(kind, name, value=None, path=None):
    """Save a preset, or delete it without a value. Returns all presets.

    Reads the file again first, as another KiCad may have changed it. Names that differ
    only in case are the same preset, because wx.Choice cannot tell them apart.
    """
    path = path or presets_path()
    presets = load_presets(path)
    presets[kind] = {k: v for k, v in presets[kind].items() if k.casefold() != name.casefold()}
    if value is not None:
        presets[kind][name] = value
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(presets, f, indent=2, ensure_ascii=False)
    os.replace(path + ".new", path)
    return presets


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


def find_blender():
    """Blender's program file, or None."""
    if sys.platform == "darwin":
        patterns = [os.path.join(folder, "Blender*.app/Contents/MacOS/Blender")
                    for folder in ("/Applications", os.path.expanduser("~/Applications"))]
    elif os.name == "nt":
        patterns = [os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                                 "Blender Foundation", "Blender *", "blender.exe")]
    else:
        patterns = []
    version = lambda path: [int(n) for n in re.findall(r"\d+", path)]
    for pattern in patterns:
        found = [p for p in glob.glob(pattern) if os.path.isfile(p)]
        if found:
            return max(found, key=version)
    return shutil.which("blender")


def own_config(env, folder):
    """A copy of an environment from private_config, for a kicad-cli that runs beside others."""
    if not env:
        return env
    shutil.copytree(env["KICAD_CONFIG_HOME"], folder)
    return dict(env, KICAD_CONFIG_HOME=folder)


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


def crop_image(source, output, width, height, colour=None):
    """Save the centre width x height of source as output (PNG or JPEG).

    With a colour, such as "#ffffff", the see-through parts are filled with it.
    """
    import wx

    image = wx.Image(source)
    left, top = (image.Width - width) // 2, (image.Height - height) // 2
    if not image.IsOk() or left < 0 or top < 0:
        raise RenderError("KiCad returned an unexpected picture size.")
    image = image.GetSubImage(wx.Rect(left, top, width, height))
    if colour and image.HasAlpha():
        filled = wx.Image(width, height)
        filled.SetRGB(wx.Rect(0, 0, width, height), *[int(colour[i:i + 2], 16) for i in (1, 3, 5)])
        filled.Paste(image, 0, 0, wx.IMAGE_ALPHA_BLEND_COMPOSE)
        if filled.HasAlpha():
            filled.ClearAlpha()
        image = filled
    image.SetOption(wx.IMAGE_OPTION_QUALITY, 95)
    jpeg = output.lower().endswith((".jpg", ".jpeg"))
    if not image.SaveFile(output, wx.BITMAP_TYPE_JPEG if jpeg else wx.BITMAP_TYPE_PNG):
        raise RenderError("Could not save " + output)


def crop_for(s):
    """crop_image for these settings. KiCad cannot draw a plain colour, so it is added here."""
    if s["background"] == "colour":
        return functools.partial(crop_image, colour=s["background_colour"])
    return crop_image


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
        "--quality", "user" if uses_viewer_config(s, quality) else quality, "--background",
        "opaque" if s["background"] == "opaque" else "transparent",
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
                 crop=None):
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
        self._crop = crop or crop_for(settings)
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


class Turntable:
    """Renders one full turn of the board as an animated .gif or .png. Used like Job."""

    def __init__(self, settings, board, output, cli=None, env=None, crop=None):
        self._ext = os.path.splitext(output)[1].lower()
        if self._ext not in (".gif", ".png"):
            raise ValueError("Save as .gif or .png.")
        folder = os.path.dirname(os.path.abspath(output))
        if not os.path.isdir(folder):
            raise RenderError("Folder does not exist: " + folder)
        self._settings, self._board, self.output = settings, board, output
        self._cli, self._env, self._crop = cli or find_cli(), env, crop
        self._folder = folder
        self.size = preview_size(settings["width"], settings["height"],
                                 settings["turn_size"], settings["turn_size"])
        self._lock = threading.Lock()
        self._jobs, self._cancelled, self._stopped = set(), False, False

    def cancel(self):
        self._cancelled = True
        self._stop()

    def _stop(self):
        with self._lock:
            self._stopped = True
            for job in self._jobs:
                job.cancel()

    def run(self, progress=None):
        count = self._settings["turn_frames"]
        work = tempfile.mkdtemp(prefix=".studio-render-", dir=self._folder)
        paths = [os.path.join(work, "%03d.png" % n) for n in range(count)]
        # KiCad uses one core while it loads the board, so a few at a time are much faster.
        workers = min(3, max(1, (os.cpu_count() or 1) // 3))
        share = 60 if self._ext == ".gif" else 100  # percent of the time spent on rendering
        done = []

        def render(worker):
            env = own_config(self._env, os.path.join(work, "config-%d" % worker))
            for n in range(worker, count, workers):
                turned = dict(self._settings, rotate_z=self._settings["rotate_z"] + 360 * n / count)
                with self._lock:
                    if self._stopped:
                        raise Cancelled()
                    job = Job(turned, self._board, paths[n], size=self.size, cli=self._cli,
                              env=env, crop=self._crop)
                    self._jobs.add(job)
                try:
                    job.run()
                finally:
                    with self._lock:
                        self._jobs.discard(job)
                done.append(n)
                if progress:
                    progress(share * len(done) // count)

        def guarded(worker):
            try:
                render(worker)
            except Exception as error:
                self._stop()  # the other workers need not finish
                return error

        def encoded(frames):
            if self._cancelled:
                raise Cancelled()
            if progress:
                progress(share + (100 - share) * frames // count)

        try:
            with ThreadPoolExecutor(workers) as pool:
                errors = [e for e in pool.map(guarded, range(workers)) if e]
            if self._cancelled:
                raise Cancelled()
            if errors:
                raise next((e for e in errors if not isinstance(e, Cancelled)), errors[0])
            final = os.path.join(work, "final" + self._ext)
            delay = round(self._settings["turn_seconds"] * 1000 / count)
            if self._ext == ".gif":
                animation.write_gif(paths, final, delay, encoded)
            else:
                animation.write_apng(paths, final, delay)
            if self._cancelled:
                raise Cancelled()
            os.replace(final, self.output)
            return self.output
        finally:
            shutil.rmtree(work, ignore_errors=True)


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


class BlenderJob:
    """Renders a still picture, or one turn of the board as an .mp4, in Blender. Used like Job."""

    def __init__(self, settings, board, output, env=None, cli=None, blender=None):
        ext = os.path.splitext(output)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".mp4"):
            raise ValueError("Save as .png, .jpg or .mp4.")
        self._folder = os.path.dirname(os.path.abspath(output))
        if not os.path.isdir(self._folder):
            raise RenderError("Folder does not exist: " + self._folder)
        self._blender = blender or find_blender()
        if not self._blender:
            raise RenderError("Blender was not found. It is free at blender.org.")
        self._cli, self._env, self._board = cli or find_cli(), env, board
        self.output, self._ext = output, ext
        self.size = settings["width"], settings["height"]
        self._scene = dict(settings, board=os.path.abspath(board), samples=BLENDER_SAMPLES[settings["quality"]])
        if ext == ".mp4":
            # The video format only allows even sizes.
            self.size = tuple(max(2, v // 2 * 2) for v in preview_size(
                *self.size, settings["turn_size"], settings["turn_size"]))
            self._scene.update(frames=round(settings["turn_seconds"] * MOVIE_FPS),
                               samples=self._scene["samples"] // 2)
        self._scene.update(width=self.size[0], height=self.size[1])
        self._lock = threading.Lock()
        self._export = self._process = None
        self._cancelled = False

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._export:
                self._export.cancel()
            if self._process and self._process.poll() is None:
                self._process.kill()

    def run(self, progress=None):
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
        work, log = tempfile.mkdtemp(prefix=".studio-render-", dir=self._folder), []
        try:
            glb, final = os.path.join(work, "board.glb"), os.path.join(work, "final" + self._ext)
            export = MeshExport(self._board, glb, own_config(self._env, os.path.join(work, "config")), self._cli)
            with self._lock:
                if self._cancelled:
                    raise Cancelled()
                self._export = export
            export.run()
            config = os.path.join(work, "scene.json")
            with open(config, "w", encoding="utf-8") as f:
                json.dump(dict(self._scene, glb=glb), f)
            # KiCad's own Python settings must not reach Blender's Python.
            env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_scene.py")
            with self._lock:
                if self._cancelled:
                    raise Cancelled()
                self._process = subprocess.Popen(
                    [self._blender, "--background", "--factory-startup", "--python-exit-code", "3",
                     "--python", script, "--", config, final],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", env=env, **flags)
            with self._process.stdout as lines:
                for line in lines:
                    match = re.match(r"Rendering:\s*(\d+)\s*%", line)
                    if match and progress:
                        progress(int(match.group(1)))
                    elif line.strip():
                        log = (log + [line.rstrip()])[-6:]
            code = self._process.wait()
            if self._cancelled:
                raise Cancelled()
            if code or not os.path.isfile(final):
                raise RenderError("Blender could not render the board.\n\n" + "\n".join(log))
            os.replace(final, self.output)
            return self.output
        finally:
            shutil.rmtree(work, ignore_errors=True)
