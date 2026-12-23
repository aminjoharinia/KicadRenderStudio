import os
import shutil
import tempfile
import threading
import time

import wx
import wx.glcanvas

from . import engine, gpu

PREVIEW_DELAY_MS = 250
WATCH_MS = 1000  # how often to look for a saved or changed board
CUSTOM = "Custom"
CINEMATIC_SECONDS = 16
# What the GPU view shows.
LIVE_KEYS = ("side", "rotate_x", "rotate_z", "zoom", "pan_x", "pan_y", "perspective",
             "lights", "background", "background_colour", "width", "height")
BACKGROUND = (34, 35, 38)
QUALITIES = [("fast", "Fast"), ("high", "High"), ("basic", "Draft"),
             ("user", "Same as 3D viewer")]


# What the preview uses; "image" is the quality chosen for the image.
# "live" is the GPU view all the time, without raytracing.
PREVIEW_QUALITIES = [("live", "Live, like KiCad"), ("fast", "Fast preview"), ("basic", "Draft preview"), ("image", "Image quality")]
GAP, LABEL_WIDTH, SWATCH = 12, 84, (44, 24)
PREVIEW_MARGIN = 20
CELL = 12  # checkerboard squares
# Boards already loaded for the live view, so that the window opens at once the next
# time: {board path: (time it was saved, gpu.Mesh)}
MESHES = {}
ACCENT = (10, 108, 245)
WARNING = (214, 120, 0)


def theme():
    if wx.SystemSettings.GetAppearance().IsDark():
        return {"window": wx.Colour(28, 28, 30), "card": wx.Colour(42, 42, 45),
                "line": wx.Colour(62, 62, 66), "faint": wx.Colour(152, 152, 158)}
    return {"window": wx.Colour(240, 240, 243), "card": wx.Colour(255, 255, 255),
            "line": wx.Colour(218, 218, 223), "faint": wx.Colour(112, 112, 118)}


class Card(wx.Panel):
    """A rounded panel with a title. Put controls in body, and extras in header."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetBackgroundColour(theme()["card"])
        label = wx.StaticText(self, label=title)
        label.SetFont(label.GetFont().Bold().Scaled(1.1))
        self.header = wx.BoxSizer(wx.HORIZONTAL)
        self.header.Add(label, 0, wx.ALIGN_CENTER_VERTICAL)
        self.body = wx.BoxSizer(wx.VERTICAL)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(self.header, 0, wx.EXPAND | wx.ALL, 14)
        outer.Add(self.body, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 14)
        self.SetSizer(outer)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: (self.Refresh(), e.Skip()))

    def _paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(theme()["window"]))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        gc.SetBrush(wx.Brush(theme()["card"]))
        gc.SetPen(wx.Pen(theme()["line"]))
        w, h = self.GetClientSize()
        gc.DrawRoundedRectangle(0.5, 0.5, w - 1, h - 1, 10)


class Segments(wx.Panel):
    """Two or more joined buttons, one of them selected."""

    def __init__(self, parent, labels, picked):
        super().__init__(parent, size=(70 * len(labels), 26))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.labels, self.selection, self._picked = labels, 0, picked
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._click)

    def select(self, number):
        if number != self.selection:
            self.selection = number
            self.Refresh()

    def _click(self, event):
        self._picked(min(len(self.labels) - 1, max(0, event.GetX() * len(self.labels) // self.GetClientSize().x)))

    def _paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(theme()["card"]))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        w, h = self.GetClientSize()
        part = w / len(self.labels)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(theme()["line"]))
        gc.DrawRoundedRectangle(0, 0, w, h, 7)
        gc.SetBrush(wx.Brush(wx.Colour(*ACCENT)))
        gc.DrawRoundedRectangle(self.selection * part + 2, 2, part - 4, h - 4, 5)
        for number, label in enumerate(self.labels):
            chosen = number == self.selection
            gc.SetFont(self.GetFont(), wx.WHITE if chosen else wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT))
            tw, th = gc.GetTextExtent(label)
            gc.DrawText(label, number * part + (part - tw) / 2, (h - th) / 2)


class Slider(wx.Panel):
    """Drawn here because wx.Slider on macOS is cut off and not centred on its row."""

    KNOB = 8

    def __init__(self, parent, low, high, slid):
        super().__init__(parent, size=(80, 24))
        self.SetMinSize((80, 24))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._low, self._high, self._slid = low, high, slid
        self._value = low
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: (self.Refresh(), e.Skip()))
        self.Bind(wx.EVT_LEFT_DOWN, self._down)
        self.Bind(wx.EVT_MOTION, lambda e: self.HasCapture() and self._follow(e))
        self.Bind(wx.EVT_LEFT_UP, lambda e: self.HasCapture() and self.ReleaseMouse())
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, lambda e: None)

    def AcceptsFocus(self):
        return False  # the number beside it takes the keyboard

    def GetValue(self):
        return self._value

    def SetValue(self, value):
        value = min(self._high, max(self._low, value))
        if value != self._value:
            self._value = value
            self.Refresh()

    def _down(self, event):
        if not self.HasCapture():
            self.CaptureMouse()
        self._follow(event)

    def _follow(self, event):
        room = max(1, self.GetClientSize().x - 2 * self.KNOB)
        part = min(1, max(0, (event.GetX() - self.KNOB) / room))
        before = self._value
        self.SetValue(round(self._low + part * (self._high - self._low)))
        if self._value != before:
            self._slid()

    def _paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(theme()["card"]))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        w, h = self.GetClientSize()
        room = w - 2 * self.KNOB
        spot = lambda value: self.KNOB + room * (value - self._low) / (self._high - self._low)
        # Filled from zero, so that angles and moves show their direction.
        start, end = spot(min(self._high, max(self._low, 0))), spot(self._value)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(theme()["line"]))
        gc.DrawRoundedRectangle(self.KNOB, h / 2 - 2, room, 4, 2)
        gc.SetBrush(wx.Brush(wx.Colour(*ACCENT)))
        gc.DrawRectangle(min(start, end), h / 2 - 2, abs(end - start), 4)
        gc.SetBrush(wx.Brush(wx.WHITE))
        gc.SetPen(wx.Pen(wx.Colour(150, 150, 156)))
        gc.DrawEllipse(end - self.KNOB + 0.5, h / 2 - self.KNOB + 0.5, 2 * self.KNOB - 1, 2 * self.KNOB - 1)


class NumberSlider:
    """A slider with its value beside it, which can also be typed. Add .row to a sizer."""

    def __init__(self, parent, low, high, changed):
        self._low, self._high, self._changed = low, high, changed
        self.slider = Slider(parent, low, high, self._slid)
        self.text = wx.TextCtrl(parent, size=(48, -1), style=wx.TE_RIGHT | wx.TE_PROCESS_ENTER)
        self.row = wx.BoxSizer(wx.HORIZONTAL)
        self.row.Add(self.slider, 1, wx.ALIGN_CENTER_VERTICAL)
        self.row.Add(self.text, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        self.text.Bind(wx.EVT_TEXT_ENTER, self._typed)
        self.text.Bind(wx.EVT_KILL_FOCUS, lambda e: (self._typed(), e.Skip()))

    def GetValue(self):
        return self.slider.GetValue()

    def SetValue(self, value):
        self.slider.SetValue(value)
        if self.text.GetValue() != str(value):
            self.text.ChangeValue(str(value))

    def _slid(self):
        self.SetValue(self.slider.GetValue())
        self._changed()

    def _typed(self, _event=None):
        before = self.GetValue()
        try:
            value = min(self._high, max(self._low, round(float(self.text.GetValue()))))
        except (ValueError, OverflowError):
            value = before
        self.SetValue(value)
        if value != before:
            self._changed()


class LiveView(wx.glcanvas.GLCanvas):
    """The GPU picture shown over the preview while the camera moves."""

    def __init__(self, parent):
        attributes = wx.glcanvas.GLAttributes()
        attributes.PlatformDefaults().RGBA().DoubleBuffer().Depth(24).SampleBuffers(1).Samplers(4).EndList()
        super().__init__(parent, attributes)
        self.Hide()
        self.context = wx.glcanvas.GLContext(self)
        self.scene = self.settings = None
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_ERASE_BACKGROUND, lambda e: None)

    def load(self, mesh):
        hidden = not self.IsShown()
        if hidden:  # wx refuses to use a hidden canvas, so show one pixel of it
            self.SetSize(0, 0, 1, 1)
            self.Show()
        try:
            self.SetCurrent(self.context)
            if self.scene:
                self.scene.gl.glDeleteLists(self.scene.list, 1)
            self.scene = None
            self.scene = gpu.Scene(mesh)
        finally:
            if hidden:
                self.Hide()

    def _paint(self, _event):
        wx.PaintDC(self)
        if not self.scene or not self.settings:
            return
        scale = self.GetContentScaleFactor()
        width, height = (max(1, round(v * scale)) for v in self.GetClientSize())
        self.SetCurrent(self.context)
        self.scene.draw(self.settings, width, height, CELL * scale)
        self.SwapBuffers()


class Preview(wx.Panel):
    """Shows the latest preview. As in KiCad: left drag turns the board, middle or right
    drag moves it, and the wheel zooms."""

    def __init__(self, parent, on_orbit, on_zoom, on_pan):
        super().__init__(parent, size=(720, 520))
        self.SetMinSize((420, 320))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.image = None
        self.message = ""
        self._drag = None
        self._scaled = None
        self._on_orbit, self._on_zoom, self._on_pan = on_orbit, on_zoom, on_pan
        self._panning = False
        self.live = None
        self._settled = True  # the last picture matches the camera
        self.Bind(wx.EVT_SIZE, self._resized)
        self.Bind(wx.EVT_PAINT, self._paint)
        self._bind_mouse(self)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, lambda e: self._end_drag())
        self.Bind(wx.EVT_MOUSEWHEEL, self._wheel)

    def load(self, mesh):
        """Turn on the GPU view. Without it the last picture stays until the next is ready."""
        if not self.live:
            self.live = LiveView(self)
            # The wheel goes to the window under the pointer. A drag stays with this one.
            self.live.Bind(wx.EVT_MOUSEWHEEL, self._wheel)
            self._bind_mouse(self.live)
        self.live.load(mesh)

    def picture_rect(self, width, height):
        """Where a width x height picture goes, with a margin around it."""
        w, h = self.GetClientSize()
        box_w, box_h = max(1, w - 2 * PREVIEW_MARGIN), max(1, h - 2 * PREVIEW_MARGIN)
        iw, ih = engine.preview_size(width, height, box_w, box_h)
        return wx.Rect((w - iw) // 2, (h - ih) // 2, iw, ih)

    def move_camera(self, settings):
        """Show these settings at once on the GPU."""
        if not self.live or not self.live.scene:
            return
        self.live.SetSize(self.picture_rect(settings["width"], settings["height"]))
        self.live.settings = dict(settings)
        self._settled = False
        self.message = ""  # such as "Loading the live view..."
        self.live.Show()
        self.live.Refresh(False)
        self.Refresh()

    def _resized(self, event):
        self.Refresh()
        if self.live and self.live.IsShown() and self.live.settings:
            self.move_camera(self.live.settings)
        event.Skip()

    def ready(self):
        return bool(self.live and self.live.scene)

    def _wheel(self, event):
        self._on_zoom(3 if event.GetWheelRotation() > 0 else -3)

    def show(self, image, message=""):
        if image:
            self.image, self._scaled = image, None
        self._settled = True
        if self.live and self._drag is None:
            self.live.Hide()
        self.message = message
        self.Refresh()

    def _bind_mouse(self, window):
        for down, up in ((wx.EVT_LEFT_DOWN, wx.EVT_LEFT_UP), (wx.EVT_MIDDLE_DOWN, wx.EVT_MIDDLE_UP),
                         (wx.EVT_RIGHT_DOWN, wx.EVT_RIGHT_UP)):
            window.Bind(down, self._down)
            window.Bind(up, self._up)
        window.Bind(wx.EVT_MOTION, self._move)

    def _down(self, event):
        if self._drag is not None:
            return  # a second button during a drag changes nothing
        self._panning = not event.LeftDown()
        self._drag = wx.GetMousePosition()
        if not self.HasCapture():
            self.CaptureMouse()

    def _up(self, event):
        if self._drag is None or event.LeftUp() == self._panning:
            return  # not the button that started the drag
        if self.HasCapture():
            self.ReleaseMouse()
        self._end_drag()

    def _end_drag(self):
        self._drag = None
        if self.live and self._settled:
            self.live.Hide()

    def _move(self, event):
        if self._drag is None or not event.Dragging():
            return
        pos = wx.GetMousePosition()  # on screen, as the GPU view may cover this window
        dx, dy = pos.x - self._drag.x, pos.y - self._drag.y
        if self._panning:
            self._on_pan(dx, dy)
        else:
            self._on_orbit(dx * 0.5, dy * 0.5)
        self._drag = pos

    def _paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(wx.Colour(*BACKGROUND)))
        dc.Clear()
        live = self.live and self.live.IsShown()
        if live or self.image:
            x, y, iw, ih = (self.live.GetRect() if live else
                            self.picture_rect(self.image.Width, self.image.Height))
            dc.SetPen(wx.Pen(wx.Colour(112, 114, 120)))
            dc.SetBrush(wx.TRANSPARENT_BRUSH)
            dc.DrawRectangle(x - 1, y - 1, iw + 2, ih + 2)
        if self.image and not live:
            if self.image.HasAlpha():
                self._checkerboard(dc, x, y, iw, ih)
            # The picture has one pixel for each screen pixel, so it is sharp on Retina screens.
            factor = self.GetContentScaleFactor()
            size = round(iw * factor), round(ih * factor)
            if not self._scaled or self._scaled.GetSize() != size:
                image = self.image
                if image.GetSize() != size:
                    image = image.Scale(*size, wx.IMAGE_QUALITY_HIGH)
                self._scaled = wx.Bitmap(image)
            wx.GraphicsContext.Create(dc).DrawBitmap(self._scaled, x, y, iw, ih)
        if self.message:
            dc.SetTextForeground(wx.Colour(235, 235, 235))
            dc.DrawText(self.message, 12, 10)

    @staticmethod
    def _checkerboard(dc, x, y, w, h, cell=CELL):
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.SetBrush(wx.Brush(wx.Colour(*gpu.CHECKER[0])))
        dc.DrawRectangle(x, y, w, h)
        dc.SetBrush(wx.Brush(wx.Colour(*gpu.CHECKER[1])))
        for row in range(0, h, cell):
            for col in range((row // cell % 2) * cell, w, cell * 2):
                dc.DrawRectangle(x + col, y + row, min(cell, w - col), min(cell, h - row))


class StudioWindow(wx.Frame):
    def __init__(self, parent, board_path, kicad_settings, change_count):
        """change_count() returns a number that KiCad raises with every change to the board."""
        super().__init__(parent, title="Render Studio - " + os.path.basename(board_path),
                         size=(1300, 900))
        self.board = board_path
        self.s = engine.load_settings()
        self.presets = engine.load_presets()
        self.has_blender = bool(engine.find_blender())
        if not self.has_blender:
            self.s["renderer"] = "kicad"
        self.s["preview_quality"] = "live"  # always opens like KiCad's 3D viewer
        self.live_failed = False
        self.temp = tempfile.mkdtemp(prefix="studio-render-")
        self.env = engine.private_config(kicad_settings, os.path.join(self.temp, "config"))
        self.viewer_envs = {
            (quality, floor): engine.viewer_config(
                kicad_settings, os.path.join(self.temp, "%s-%d" % (quality, floor)), render, floor)
            for quality, floor, render in (("fast", False, engine.FAST), ("fast", True, engine.FAST),
                                           ("high", False, engine.HIGH))}
        self.mesh_env = engine.private_config(kicad_settings, os.path.join(self.temp, "mesh"))
        self.mesh_job = None
        self.mesh_time = None
        self.preview_job = None
        self.final_job = None
        self.closed = False
        self.generation = 0
        self.timer = wx.Timer(self)
        self.watch = wx.Timer(self)
        self.board_time = self._saved_time()
        self._change_count = change_count
        self._launch_count = None
        self._launch_unsaved = False
        self._build()
        self._show_settings()
        self.Bind(wx.EVT_TIMER, self._start_preview, self.timer)
        self.Bind(wx.EVT_TIMER, self._check_board, self.watch)
        self.Bind(wx.EVT_CLOSE, self._close)
        self.timer.StartOnce(50)
        self.watch.Start(WATCH_MS)

    # ---- layout ----

    def _build(self):
        root = self.root = wx.Panel(self)
        root.SetBackgroundColour(theme()["window"])

        # The preview has its own panel and its own quality.
        left = Card(root, "Preview")
        self.size_label = wx.StaticText(left)
        self.state = wx.StaticText(left, label="Rendering...")
        for label in (self.size_label, self.state):
            label.SetForegroundColour(theme()["faint"])
        self.sides = Segments(left, ["Front", "Back"], lambda n: self._pick_side(["top", "bottom"][n]))
        self.preview_quality = wx.Choice(left, choices=[label for _, label in PREVIEW_QUALITIES])
        self.preview_quality.Bind(wx.EVT_CHOICE, self._changed)
        left.header.Add(self.size_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 10)
        left.header.Add(self.state, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        left.header.AddStretchSpacer()
        for item, gap in ((self.sides, 0), (self.preview_quality, 12)):
            left.header.Add(item, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, gap)
        self.preview = Preview(left, self._orbit, self._zoom, self._pan)
        left.body.Add(self.preview, 1, wx.EXPAND)

        side = wx.ScrolledWindow(root, style=wx.VSCROLL)
        side.SetBackgroundColour(theme()["window"])
        side.SetScrollRate(0, 12)
        column = wx.BoxSizer(wx.VERTICAL)

        def section(title):
            card = Card(side, title)
            column.Add(card, 0, wx.EXPAND | wx.BOTTOM | wx.RIGHT, GAP)
            return card

        card = section("Image")
        self.size = self._choice(card, "Size", [], self._pick_size, "size")
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.width = wx.SpinCtrl(card, min=engine.MIN_SIZE, max=engine.MAX_SIZE, size=(90, -1))
        self.height = wx.SpinCtrl(card, min=engine.MIN_SIZE, max=engine.MAX_SIZE, size=(90, -1))
        row.Add(self.width, 1)
        row.Add(wx.StaticText(card, label="\u00d7"), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)
        row.Add(self.height, 1)
        self._row(card, "Pixels", row)
        self.renderer = self._choice(card, "Renderer", ["KiCad", "Blender" if self.has_blender else "Blender (not installed)"])
        self.renderer.Enable(self.has_blender)
        self.quality = self._choice(card, "Quality", [label for _, label in QUALITIES])
        self.background = wx.Choice(card, choices=["Transparent", "Filled", "Colour"])
        self.background.Bind(wx.EVT_CHOICE, self._changed)
        self.background_colour = wx.ColourPickerCtrl(card, size=SWATCH)
        self.background_colour.Bind(wx.EVT_COLOURPICKER_CHANGED, self._changed)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.background, 1, wx.ALIGN_CENTER_VERTICAL)
        row.Add(self.background_colour, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        self._row(card, "Background", row)
        self.background.SetToolTip("Filled: a gradient in KiCad, a grey studio floor in Blender.\n"
                                   "Colour: your colour, as the studio floor in Blender")
        self.floor = self._check(card, "Floor with shadows (slower)")
        self.stackup = self._check(card, "Use board stackup colours")
        self.both_sides = self._check(card, "Also render the front, matching angle")

        card = section("Camera")
        self.camera = self._choice(card, "View", [], self._pick_camera, "camera")
        self.rotate_x = self._slider(card, "Tilt", -180, 180)
        self.rotate_z = self._slider(card, "Turn", -180, 180)
        self.zoom = self._slider(card, "Zoom %", 20, 300)
        self.pan_x = self._slider(card, "Left / right", -50, 50)
        self.pan_y = self._slider(card, "Up / down", -50, 50)
        self.perspective = self._check(card, "Perspective")

        card = section("Lights")
        self.lighting = self._choice(card, "Setup", [], self._pick_lighting, "lights")
        self.lights = {key: self._light(card, label) for key, label in
                       (("top", "Top"), ("side", "Sides"), ("camera", "Camera"), ("bottom", "Bottom"))}
        self.elevation = self._slider(card, "Side height", 0, 90, swatch=True)
        self.pickers = {"size": (self.size, [n for n, _, _ in engine.SIZES]),
                        "camera": (self.camera, list(engine.CAMERAS)),
                        "lights": (self.lighting, list(engine.LIGHTING))}
        self._fill_pickers()

        card = section("Turntable")
        self.turn_size = self._choice(card, "Longest side", ["%d pixels" % v for v in engine.CHOICES["turn_size"]])
        self.turn_frames = self._choice(card, "Frames", [str(v) for v in engine.CHOICES["turn_frames"]])
        self.turn_seconds = self._slider(card, "Seconds", 1, 60)
        self.turn_style = self._choice(card, "Movie", ["Simple turn", "Cinematic, zooms in and out"], self._pick_style)
        self.turn_style.SetToolTip("How the camera moves in an MP4 movie by Blender")
        self.turn_zoom = self._slider(card, "Zoom in %", 100, 300)
        self.turntable = wx.Button(card, label="Save turntable...")
        self.turntable.SetToolTip("One full turn of the board from this view: an animated GIF or PNG by KiCad,"
                                  " or an MP4 movie by Blender with %d frames per second" % engine.MOVIE_FPS)
        self.turntable.Bind(wx.EVT_BUTTON, self._save_turntable)
        self._row(card, "", self.turntable)
        side.SetSizer(column)
        side.SetMinSize((410, -1))

        self.status = wx.StaticText(root, style=wx.ST_ELLIPSIZE_MIDDLE)
        self.unsaved = wx.StaticText(root, label="Unsaved changes in the PCB Editor will not be rendered")
        self.unsaved.SetForegroundColour(wx.Colour(*WARNING))
        self.unsaved.Hide()
        self.open_after = wx.CheckBox(root, label="Open when finished")
        self.open_after.SetToolTip("Opens the saved picture, animation or movie in your usual app for such files")
        self.open_after.Bind(wx.EVT_CHECKBOX, lambda e: self.s.update(open_after=self.open_after.GetValue()))
        self.gauge = wx.Gauge(root, range=100, size=(160, -1))
        self.reset = wx.Button(root, label="Reset")
        self.cancel = wx.Button(root, label="Cancel")
        self.render = wx.Button(root, label="Render and save...")
        self.render.SetDefault()
        self.reset.Bind(wx.EVT_BUTTON, self._reset)
        self.cancel.Bind(wx.EVT_BUTTON, lambda e: self.final_job and self.final_job.cancel())
        self.render.Bind(wx.EVT_BUTTON, self._render)
        bar = wx.BoxSizer(wx.HORIZONTAL)
        bar.Add(self.status, 1, wx.ALIGN_CENTER_VERTICAL)
        for item in (self.unsaved, self.open_after, self.gauge, self.reset, self.cancel, self.render):
            bar.Add(item, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)

        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(left, 1, wx.EXPAND | wx.BOTTOM, GAP)
        top.Add(side, 0, wx.EXPAND | wx.LEFT | wx.BOTTOM, GAP)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(top, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 16)
        outer.Add(bar, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 16)
        root.SetSizer(outer)
        self.SetMinSize((1150, 600))
        for event in (wx.EVT_SPINCTRL, wx.EVT_TEXT):
            self.width.Bind(event, self._changed)
            self.height.Bind(event, self._changed)
        self._busy(False)
        self._idle_status()

    def _row(self, card, label, item):
        """One line of a card. All labels have the same width, so all controls line up."""
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(card, label=label, size=(LABEL_WIDTH, -1)), 0, wx.ALIGN_CENTER_VERTICAL)
        row.Add(item, 1, wx.ALIGN_CENTER_VERTICAL)
        card.body.Add(row, 0, wx.EXPAND | wx.BOTTOM, 6)

    def _choice(self, card, label, names, handler=None, presets=None):
        """presets is the kind of the user's own presets that can be added to the list."""
        item = wx.Choice(card, choices=names)
        item.Bind(wx.EVT_CHOICE, handler or self._changed)
        if not presets:
            self._row(card, label, item)
            return item
        more = wx.Button(card, label="\u2026", style=wx.BU_EXACTFIT)
        more.SetToolTip("Save or delete your own presets")
        more.Bind(wx.EVT_BUTTON, lambda e: self._preset_menu(presets, more))
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(item, 1, wx.ALIGN_CENTER_VERTICAL)
        row.Add(more, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        self._row(card, label, row)
        return item

    def _check(self, card, label):
        item = wx.CheckBox(card, label=label)
        item.Bind(wx.EVT_CHECKBOX, self._changed)
        self._row(card, "", item)
        return item

    def _slider(self, card, label, low, high, swatch=False):
        item = NumberSlider(card, low, high, self._changed)
        if swatch:  # leave the room that a colour button takes in the rows above
            item.row.AddSpacer(SWATCH[0] + 8)
        self._row(card, label, item.row)
        return item

    def _light(self, card, label):
        level = NumberSlider(card, 0, 100, self._changed)
        colour = wx.ColourPickerCtrl(card, size=SWATCH)
        colour.Bind(wx.EVT_COLOURPICKER_CHANGED, self._changed)
        level.row.Add(colour, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
        self._row(card, label, level.row)
        return level, colour

    # ---- the user's own presets ----

    def _fill_pickers(self):
        for kind, (choice, built_in) in self.pickers.items():
            choice.Set(built_in + sorted(self.presets[kind], key=str.casefold) + [CUSTOM])

    def _own_preset(self, kind):
        """The name of the user's preset that matches the current values, or None."""
        value = engine.preset_value(kind, self.s)
        return next((n for n, v in self.presets[kind].items() if v == value), None)

    def _pick_own(self, kind):
        value = self.presets[kind].get(self.pickers[kind][0].GetStringSelection())
        if value:
            self.s.update(engine.preset_value(kind, value))
        return bool(value)

    def _preset_menu(self, kind, button):
        menu = wx.Menu()
        save = menu.Append(wx.ID_ANY, "Save as preset...")
        menu.Bind(wx.EVT_MENU, lambda e: wx.CallAfter(self._ask_preset, kind), save)
        name = self._own_preset(kind)
        if name:
            delete = menu.Append(wx.ID_ANY, 'Delete "%s"' % name.replace("&", "&&"))
            menu.Bind(wx.EVT_MENU, lambda e: wx.CallAfter(self._change_preset, kind, name), delete)
        button.PopupMenu(menu, 0, button.GetSize().y)
        menu.Destroy()

    def _ask_preset(self, kind):
        self._read_controls()
        title = "Save %s preset" % kind
        with wx.TextEntryDialog(self, "Name", title, self._own_preset(kind) or "") as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            name = dialog.GetValue().strip()
        if not name:
            return
        if name.casefold() in [n.casefold() for n in self.pickers[kind][1] + [CUSTOM]]:
            wx.MessageBox('"%s" is a built-in name. Choose another one.' % name, title,
                          wx.ICON_INFORMATION, self)
            return
        if name.casefold() in [n.casefold() for n in self.presets[kind]] and wx.MessageBox(
                '"%s" already exists. Replace it?' % name, title,
                wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            return
        self._change_preset(kind, name, engine.preset_value(kind, self.s))

    def _change_preset(self, kind, name, value=None):
        try:
            self.presets = engine.change_preset(kind, name, value)
        except OSError as error:
            wx.MessageBox("Could not save the presets.\n\n%s" % error, "Render Studio", wx.ICON_ERROR, self)
            return
        self._fill_pickers()
        self._match_presets()

    # ---- settings <-> controls ----

    def _show_settings(self):
        s = self.s
        self.width.SetValue(s["width"])
        self.height.SetValue(s["height"])
        self.quality.SetSelection([key for key, _ in QUALITIES].index(s["quality"]))
        self.renderer.SetSelection(engine.CHOICES["renderer"].index(s["renderer"]))
        self.background.SetSelection(engine.CHOICES["background"].index(s["background"]))
        self.background_colour.SetColour(wx.Colour(s["background_colour"]))
        self.floor.SetValue(s["floor"])
        self.stackup.SetValue(s["stackup_colors"])
        self.perspective.SetValue(s["perspective"])
        self.both_sides.SetValue(s["both_sides"])
        self.open_after.SetValue(s["open_after"])
        self.preview_quality.SetSelection([key for key, _ in PREVIEW_QUALITIES].index(s["preview_quality"]))
        for key in ("rotate_x", "rotate_z", "zoom", "pan_x", "pan_y"):
            getattr(self, key).SetValue(round(s[key]))
        for key, (level, colour) in self.lights.items():
            level.SetValue(int(s["lights"][key][0]))
            colour.SetColour(wx.Colour(s["lights"][key][1]))
        self.elevation.SetValue(int(s["lights"]["elevation"]))
        for key in ("turn_size", "turn_frames", "turn_style"):
            getattr(self, key).SetSelection(engine.CHOICES[key].index(s[key]))
        self.turn_zoom.SetValue(round(s["turn_zoom"]))
        self.turn_seconds.SetValue(round(s["turn_seconds"]))
        self._match_presets()

    def _read_controls(self):
        s = self.s
        s["width"], s["height"] = self.width.GetValue(), self.height.GetValue()
        s["quality"] = QUALITIES[self.quality.GetSelection()][0]
        s["renderer"] = engine.CHOICES["renderer"][self.renderer.GetSelection()]
        s["background"] = engine.CHOICES["background"][self.background.GetSelection()]
        s["background_colour"] = self.background_colour.GetColour().GetAsString(wx.C2S_HTML_SYNTAX).lower()
        s["floor"] = self.floor.GetValue()
        s["stackup_colors"] = self.stackup.GetValue()
        s["perspective"] = self.perspective.GetValue()
        s["both_sides"] = self.both_sides.GetValue()
        s["preview_quality"] = PREVIEW_QUALITIES[self.preview_quality.GetSelection()][0]
        for key in ("rotate_x", "rotate_z", "zoom", "pan_x", "pan_y"):
            s[key] = getattr(self, key).GetValue()
        s["lights"] = {key: [level.GetValue(), colour.GetColour().GetAsString(wx.C2S_HTML_SYNTAX).lower()]
                       for key, (level, colour) in self.lights.items()}
        s["lights"]["elevation"] = self.elevation.GetValue()
        s["turn_zoom"] = self.turn_zoom.GetValue()
        for key in ("turn_size", "turn_frames", "turn_style"):
            s[key] = engine.CHOICES[key][getattr(self, key).GetSelection()]
        s["turn_seconds"] = self.turn_seconds.GetValue()

    def _match_presets(self):
        """Select the preset names that match the current values, else Custom."""
        s = self.s
        size = next((n for n, w, h in engine.SIZES if (w, h) == (s["width"], s["height"])), CUSTOM)
        view = (s["side"], s["rotate_x"], s["rotate_z"])
        camera = next((n for n, v in engine.CAMERAS.items() if v == view), CUSTOM)
        lights = {k: tuple(v) if k != "elevation" else v for k, v in s["lights"].items()}
        lighting = next((n for n, v in engine.LIGHTING.items() if v == lights), CUSTOM)
        blender = s["renderer"] == "blender"
        self.floor.Enable(blender or s["quality"] != "user")  # KiCad ignores --floor there
        self.stackup.Enable(not blender)
        self.background_colour.Enable(s["background"] == "colour")
        self.turn_style.Enable(self.has_blender)
        for item in (self.turn_zoom.slider, self.turn_zoom.text):
            item.Enable(self.has_blender and s["turn_style"] == "cinematic")
        back = s["side"] == "bottom"
        self.sides.select(int(back))
        self.both_sides.SetLabel("Also render the %s, matching angle" % ("front" if back else "back"))
        self.size_label.SetLabel("%d \u00d7 %d" % (s["width"], s["height"]))
        self.size_label.GetParent().Layout()
        for kind, name in (("size", size), ("camera", camera), ("lights", lighting)):
            self.pickers[kind][0].SetStringSelection(self._own_preset(kind) or name)

    def _changed(self, _event=None):
        before = [self.s[key] for key in LIVE_KEYS]
        self._read_controls()
        self._match_presets()
        if before != [self.s[key] for key in LIVE_KEYS]:
            self.preview.move_camera(self.s)
        self.timer.StartOnce(PREVIEW_DELAY_MS)

    def _pick_size(self, _event):
        self._pick_own("size")
        for name, width, height in engine.SIZES:
            if name == self.size.GetStringSelection():
                self.s["width"], self.s["height"] = width, height
        self._refresh()

    def _pick_camera(self, _event):
        view = engine.CAMERAS.get(self.camera.GetStringSelection())
        if view:
            self.s["side"], self.s["rotate_x"], self.s["rotate_z"] = view
        elif self._pick_own("camera"):
            self.perspective.SetValue(self.s["perspective"])
        self._move_camera()

    def _pick_style(self, _event):
        if self.turn_style.GetSelection() == 1 and self.turn_seconds.GetValue() < CINEMATIC_SECONDS:
            self.turn_seconds.SetValue(CINEMATIC_SECONDS)  # slow, or it does not look smooth
        self._changed()

    def _pick_side(self, side):
        if side != self.s["side"]:
            self.s = engine.flipped(self.s)
        self._move_camera()

    def _pick_lighting(self, _event):
        lights = engine.LIGHTING.get(self.lighting.GetStringSelection())
        if lights:
            self.s["lights"] = dict(lights)
        if lights or self._pick_own("lights"):
            self.preview.move_camera(self.s)
        self._refresh()

    def _refresh(self):
        self._show_settings()
        self.timer.StartOnce(PREVIEW_DELAY_MS)

    def _reset(self, _event):
        self.s = engine.defaults()
        self._refresh()

    def _orbit(self, dx, dy):
        # Not rounded: slow drags move less than a degree at a time.
        wrap = lambda v: (v + 180) % 360 - 180
        self.s["rotate_z"] = wrap(self.s["rotate_z"] + dx)
        self.s["rotate_x"] = wrap(self.s["rotate_x"] + dy)
        self._move_camera()

    def _zoom(self, step):
        self.s["zoom"] = min(300, max(20, self.s["zoom"] + step))
        self._move_camera()

    def _pan(self, dx, dy):
        """Move the board by dx, dy screen points, so that it follows the pointer."""
        height = self.preview.picture_rect(self.s["width"], self.s["height"]).height
        # Camera units per point, at the board: the view is 45 degrees high.
        distance = gpu.DISTANCE / max(gpu.MIN_ZOOM, self.s["zoom"] / 100)
        step = 2 * gpu.HALF_VIEW * distance / max(1, height) / gpu.PAN_UNITS
        limit = lambda v: min(50, max(-50, v))
        self.s["pan_x"] = limit(self.s["pan_x"] + dx * step)
        self.s["pan_y"] = limit(self.s["pan_y"] - dy * step)
        self._move_camera()

    def _move_camera(self):
        for key in ("rotate_x", "rotate_z", "zoom", "pan_x", "pan_y"):
            getattr(self, key).SetValue(round(self.s[key]))
        self._match_presets()
        self.preview.move_camera(self.s)
        self.timer.StartOnce(PREVIEW_DELAY_MS)

    # ---- the board file ----

    def _saved_time(self):
        try:
            return os.path.getmtime(self.board)
        except OSError:  # missing for a moment while KiCad replaces it
            return None

    def launched(self):
        """Call this while the plugin runs. KiCad marks the board as changed right after
        any plugin has run, which must not count as a change here."""
        self._launch_unsaved = self._has_unsaved_changes()

        def after():
            if not self.closed:
                self._launch_count = self._change_count()
                self._check_board()

        wx.CallAfter(after)

    def _has_unsaved_changes(self):
        """KiCad starts the title of the PCB Editor with a star while there are unsaved changes."""
        name = os.path.splitext(os.path.basename(self.board))[0]
        parent = self.GetParent()
        if not parent or not parent.GetTitle().startswith("*" + name):
            self._launch_count = None  # saved since the launch, so the next star is a real change
            return False
        if self._launch_count is None:
            return True
        return self._launch_unsaved or self._change_count() != self._launch_count

    def _check_board(self, _event=None):
        """Update the preview after the board is saved, and warn about unsaved changes."""
        unsaved = self._has_unsaved_changes()
        if unsaved != self.unsaved.IsShown():
            self.unsaved.Show(unsaved)
            self.root.Layout()
        saved = self._saved_time()
        if saved is None or saved == self.board_time:
            return
        self.board_time = saved
        if not self.final_job:  # otherwise the preview is updated when the image is done
            self._idle_status()
            self.timer.StartOnce(PREVIEW_DELAY_MS)

    # ---- GPU view ----

    def _load_mesh(self):
        """Export the board for the GPU view, again whenever it has been saved."""
        try:
            saved = os.path.getmtime(self.board)
            if saved == self.mesh_time:
                return
            if self.mesh_job:
                self.mesh_job.cancel()
            output = os.path.join(self.temp, "board-%d.glb" % time.time_ns())
            job = engine.MeshExport(self.board, output, env=self.mesh_env)
        except (OSError, engine.RenderError):
            return
        self.mesh_time = saved
        known = MESHES.get(self.board)
        if known and known[0] == saved:
            self.mesh_job = None
            self._mesh_loaded(known[1], None)
            return
        self.mesh_job = job

        def read():
            mesh = error = None
            try:
                path = job.run()
                try:
                    pads = gpu.read_pads(self.board)
                except (OSError, ValueError):
                    pads = ()
                mesh = gpu.Mesh(path, pads)
            except Exception as problem:  # dragging then works as it does without a GPU view
                error = problem
            finally:
                if os.path.exists(output):
                    os.remove(output)
            wx.CallAfter(done, mesh, error)

        def done(mesh, error):
            if self.closed or job is not self.mesh_job:
                return
            self.mesh_job = None
            if mesh:
                MESHES[self.board] = saved, mesh
            self._mesh_loaded(mesh, error)

        threading.Thread(target=read, daemon=True).start()

    def _mesh_loaded(self, mesh, error):
        if mesh:
            try:
                self.preview.load(mesh)
            except Exception as problem:  # no usable OpenGL
                error = problem
        self.live_failed = bool(error)
        if error and not self.final_job:
            self.status.SetLabel("No live GPU view: %s" % error)
        if self.s["preview_quality"] == "live" and not self.final_job:
            self._start_preview()

    # ---- rendering ----

    def _env(self, settings):
        if engine.uses_viewer_config(settings):
            return self.viewer_envs[settings["quality"], bool(settings["floor"])]
        return self.env

    def _set_state(self, text):
        self.state.SetLabel(text)
        self.state.GetParent().Layout()

    def _start_preview(self, _event=None):
        if self.final_job or self.closed:
            return  # the final render gets the whole CPU
        self._load_mesh()
        if self.preview_job:
            self.preview_job.cancel()
            self.preview_job = None
        self.generation += 1
        live = self.s["preview_quality"] == "live"
        if live and self.preview.ready():
            self._set_state("")
            self.preview.move_camera(self.s)
            return
        if live and not self.live_failed:
            # Wait for the live view rather than raytrace; it calls back when ready.
            self._set_state("Loading the live view...")
            if not self.preview.image:
                self.preview.show(None, "Loading the live view...")
            return
        number = self.generation
        factor = self.preview.GetContentScaleFactor()
        size = [round(v * factor) for v in
                self.preview.picture_rect(self.s["width"], self.s["height"]).GetSize()]
        settings = dict(self.s)
        if settings["preview_quality"] != "image":
            # Without a live view, a raytraced picture takes its place.
            settings["quality"] = "fast" if live else settings["preview_quality"]
        output = os.path.join(self.temp, "preview-%d.png" % number)
        self._set_state("Updating...")
        try:
            job = engine.Job(settings, self.board, output, size=tuple(size), env=self._env(settings))
        except (engine.RenderError, ValueError) as error:
            self._set_state("")
            self.preview.show(None, str(error))
            return
        self.preview_job = job
        self._thread(job, lambda result, error: self._preview_done(number, output, error))

    def _preview_done(self, number, output, error):
        image = None
        if not error:
            image = wx.Image(output)
            os.remove(output)
        if number != self.generation:
            return
        self.preview_job = None
        self._set_state("")
        if isinstance(error, engine.Cancelled):
            return
        self.preview.show(image, str(error) if error else "")

    def _render(self, _event):
        self._read_controls()
        name = os.path.splitext(os.path.basename(self.board))[0]
        with wx.FileDialog(self, "Save render", os.path.dirname(self.board), name + "-render.png",
                           "PNG image (*.png)|*.png|JPEG image (*.jpg)|*.jpg",
                           wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            output = dialog.GetPath()
        self.start_final(output)

    def start_final(self, output):
        settings = dict(self.s)
        if settings["background"] == "transparent" and not output.lower().endswith(".png"):
            settings["background"] = "opaque"  # JPEG has no transparency
        queue = [(settings, output)]
        if settings["both_sides"]:
            queue.append(engine.other_side(settings, output))
            # The save dialog only asked about the first file.
            if os.path.exists(queue[1][1]) and wx.MessageBox(
                    "%s already exists. Replace it?" % os.path.basename(queue[1][1]),
                    "Render Studio", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
        if self.preview_job:
            self.preview_job.cancel()
        self._next_final(queue, [], time.time())

    def _save_turntable(self, _event):
        self._read_controls()
        name = os.path.splitext(os.path.basename(self.board))[0]
        kinds = "Animated GIF, 256 colours (*.gif)|*.gif|Animated PNG, best quality (*.png)|*.png"
        if self.has_blender:
            kinds += "|MP4 movie, rendered in Blender (*.mp4)|*.mp4"
        with wx.FileDialog(self, "Save turntable", os.path.dirname(self.board), name + "-turntable.gif", kinds,
                           wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            output = dialog.GetPath()
        self.start_turntable(output)

    def start_turntable(self, output):
        settings, started, text = dict(self.s), time.time(), ""
        if self.preview_job:
            self.preview_job.cancel()
        try:
            if output.lower().endswith(".mp4"):
                job = engine.BlenderJob(settings, self.board, output, env=self.env)
                text = "Rendering a movie of %d x %d in Blender..." % job.size
            else:
                job = engine.Turntable(settings, self.board, output, env=self._env(settings))
                text = "Rendering a turntable, %d frames of %d x %d..." % (settings["turn_frames"], *job.size)
        except (engine.RenderError, ValueError) as error:
            self._final_done([], started, error)
            return
        self.final_job = job
        self._busy(True)
        self.status.SetLabel(text)
        first = []

        def progress(percent):
            self._progress(percent)
            first.append((percent, time.time()))
            done, passed = percent - first[0][0], time.time() - first[0][1]
            if isinstance(job, engine.BlenderJob) and done >= 3 and not self.closed:
                left = passed / done * (100 - percent) / 60
                self.status.SetLabel("%s %s" % (text, "about %d min left" % round(left) if left >= 1.5 else
                                                "about a minute left" if left > 0.5 else "almost done"))

        self._thread(job, lambda _result, error: self._final_done([] if error else [output], started, error), progress)

    def _next_final(self, queue, saved, started):
        (settings, output), rest = queue[0], queue[1:]
        total = len(saved) + len(queue)
        try:
            if settings["renderer"] == "blender":
                job = engine.BlenderJob(settings, self.board, output, env=self.env)
            else:
                job = engine.Job(settings, self.board, output, env=self._env(settings))
        except (engine.RenderError, ValueError) as error:
            self._final_done(saved, started, error)
            return
        self.final_job = job
        self._busy(True)
        self.gauge.SetValue(100 * len(saved) // total)
        count = " (%d of %d)" % (len(saved) + 1, total) if total > 1 else ""
        place = " in Blender" if settings["renderer"] == "blender" else ""
        self.status.SetLabel("Rendering %d x %d%s%s..." % (settings["width"], settings["height"], place, count))

        def done(_result, error):
            if not error and rest:
                self._next_final(rest, saved + [output], started)
            else:
                self._final_done(saved if error else saved + [output], started, error)

        self._thread(job, done, lambda p: self._progress((100 * len(saved) + p) // total))

    def _progress(self, percent):
        if not self.closed:
            self.gauge.SetValue(percent)

    def _final_done(self, saved, started, error):
        self.final_job = None
        self._busy(False)
        names = " and ".join([saved[0]] + [os.path.basename(p) for p in saved[1:]]) if saved else "Nothing"
        if isinstance(error, engine.Cancelled):
            self.status.SetLabel("Cancelled. %s was saved." % names)
        elif error:
            self._idle_status()
            if saved:
                self.status.SetLabel("Only %s was saved." % names)
            wx.MessageBox(str(error), "Render Studio", wx.ICON_ERROR, self)
        else:
            text = "Saved %s in %.1f s" % (names, time.time() - started)
            # The setting is read now, so it can still be changed during a long render.
            if self.s["open_after"]:
                failed = [p for p in saved if not wx.LaunchDefaultApplication(p)]
                if failed:
                    text += ", but no app could open it"
            self.status.SetLabel(text)
        self.timer.StartOnce(PREVIEW_DELAY_MS)

    def _thread(self, job, done, progress=None):
        def finish(result, error):
            if not self.closed:
                done(result, error)

        def work():
            result = error = None
            try:
                result = job.run(progress and (lambda p: wx.CallAfter(progress, p)))
            except Exception as problem:  # shown to the user by done()
                error = problem
            wx.CallAfter(finish, result, error)

        threading.Thread(target=work, daemon=True).start()

    def _busy(self, busy):
        self.gauge.Show(busy)
        self.gauge.SetValue(0)
        self.cancel.Show(busy)
        self.render.Enable(not busy)
        self.turntable.Enable(not busy)
        self.render.GetParent().Layout()

    def _idle_status(self):
        saved = time.strftime("%H:%M on %d %b", time.localtime(self.board_time))
        self.status.SetLabel("Renders the board as last saved, at " + saved)

    def _close(self, event):
        self.closed = True
        self.timer.Stop()
        self.watch.Stop()
        for job in (self.preview_job, self.final_job, self.mesh_job):
            if job:
                job.cancel()
        try:
            engine.save_settings(self.s)
        except OSError:
            pass
        shutil.rmtree(self.temp, ignore_errors=True)
        event.Skip()
