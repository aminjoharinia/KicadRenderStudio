import json, os, shutil, stat, struct, sys, tempfile, threading, time, unittest, zlib
# Import engine alone: the package's __init__ needs a running KiCad.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "studio_render"))
import animation
import engine
import gpu


class Args(unittest.TestCase):
    def value(self, flag, **changes):
        args = engine.build_args(dict(engine.defaults(), **changes), "b.kicad_pcb", "o.png")
        return args[args.index(flag) + 1]

    def test_negative_angles_never_start_with_dash(self):
        self.assertEqual(self.value("--rotate", rotate_x=-45, rotate_z=-30), "315,0,330")

    def test_negative_pan_is_quoted(self):
        self.assertEqual(self.value("--pan", pan_x=-3), "'-3,0,0'")

    def test_light_mixes_brightness_and_colour(self):
        self.assertEqual(engine.light_value((50, "#ff0000")), "0.500,0.000,0.000")

    def test_background_colour_is_rendered_transparent(self):
        for background, sent in (("transparent", "transparent"), ("opaque", "opaque"), ("colour", "transparent")):
            self.assertEqual(self.value("--background", background=background), sent)

    def test_size_limits(self):
        with self.assertRaises(ValueError):
            self.value("--width", width=99999)

    def test_invalid_size_leaves_no_work_folder(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                engine.Job(dict(engine.defaults(), width=1), "b", os.path.join(d, "o.png"), cli="x")
            self.assertEqual(os.listdir(d), [])

    def test_fast_uses_the_prepared_viewer_settings(self):
        self.assertEqual(self.value("--quality", quality="fast"), "user")
        self.assertEqual(self.value("--quality", quality="high"), "user")
        self.assertEqual(self.value("--quality", quality="high", floor=True), "high")
        with tempfile.TemporaryDirectory() as d:
            source = os.path.join(d, "10.0")
            os.mkdir(source)
            path = os.path.join(source, "3d_viewer.json")
            with open(path, "w") as f:
                f.write('{"render": {"show_zones": true, "raytrace_backfloor": true}}')
            env = engine.viewer_config(source, os.path.join(d, "copy"), engine.FAST)
            with open(os.path.join(env["KICAD_CONFIG_HOME"], "10.0", "3d_viewer.json")) as f:
                render = json.load(f)["render"]
            self.assertTrue(render["show_zones"])
            self.assertFalse(render["raytrace_backfloor"])
            with open(path) as f:
                self.assertIn('"raytrace_backfloor": true', f.read())

    def test_other_side_reverses_the_turn(self):
        front = dict(engine.defaults(), rotate_x=-10, rotate_z=2)
        back, name = engine.other_side(front, "/a/b.png")
        self.assertEqual((back, name), (dict(front, side="bottom", rotate_z=-2), "/a/b-back.png"))
        self.assertEqual(engine.other_side(back, "b.jpg"), (front, "b-front.jpg"))

    def test_presets_build(self):
        for lights in engine.LIGHTING.values():
            self.value("--light-top", lights=lights)

    def test_returned_sizes_match_kicad(self):
        for asked, returned in ((400, 368), (401, 392), (428, 392), (429, 424), (624, 592), (625, 616),
                                (801, 784), (1120, 1096), (1992, 1960), (3912, 3896), (8000, 7984)):
            self.assertEqual(engine.returned_size(asked), returned)
        for size in range(engine.MIN_SIZE, engine.MAX_SIZE + 1):
            width, height, scale = engine.padded(size, size)
            self.assertEqual(scale, height / size)
            self.assertTrue(size <= engine.returned_size(width) <= size + 64)

    def test_preview_keeps_aspect(self):
        self.assertEqual(engine.preview_size(3840, 2160, 800, 800), (800, 450))


class Settings(unittest.TestCase):
    def test_round_trip_and_damaged_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x", "s.json")
            engine.save_settings(dict(engine.defaults(), width=1234), path)
            self.assertEqual(engine.load_settings(path)["width"], 1234)
            for bad in ("{", "[]", '{"width": "no"}', '{"lights": 3}', '{"lights": {"top": [1, "red"]}}',
                        '{"quality": "ultra"}', '{"background": "x"}', '{"side": "left"}',
                        '{"preview_quality": 1}', '{"floor": "no"}', '{"zoom": NaN}', '{"width": 100.5}',
                        '{"turn_style": "x"}', '{"turn_zoom": 50}', '{"turn_seconds": 61}',
                        '{"background_colour": "red"}', '{"background_colour": 3}', '{"turn_frames": 36.0}', '{"turn_size": 641}', '{"turn_seconds": 0}', '{"quality": []}', '{"lights": {"top": ["35", "#ffffff"]}}',
                        '{"lights": {"elevation": null}}'):
                with open(path, "w") as f:
                    f.write(bad)
                self.assertEqual(engine.load_settings(path), engine.defaults(), bad)


class Presets(unittest.TestCase):
    def test_save_replace_delete_and_damaged_entries(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x", "p.json")
            s = dict(engine.defaults(), rotate_z=12.4, zoom=80, width=1000)
            for kind in engine.PRESET_KEYS:
                engine.change_preset(kind, "Mine", engine.preset_value(kind, s), path)
            found = engine.load_presets(path)
            self.assertEqual(found["size"]["Mine"], {"width": 1000, "height": 2160})
            self.assertEqual((found["camera"]["Mine"]["rotate_z"], found["camera"]["Mine"]["zoom"]), (12, 80))
            self.assertEqual(found["lights"]["Mine"], engine.preset_value("lights", s))

            found = engine.change_preset("size", "MINE", {"width": 500, "height": 400}, path)
            self.assertEqual(found["size"], {"MINE": {"width": 500, "height": 400}})
            self.assertEqual(engine.change_preset("camera", "Mine", None, path)["camera"], {})
            self.assertEqual(os.listdir(os.path.dirname(path)), ["p.json"])

            with open(path, "w") as f:
                f.write('{"size": {"a": {"width": 1, "height": 2}, "b": 3, "ok": {"width": 100, "height": 200}},'
                        ' "camera": [], "lights": {"c": {"lights": {"top": []}}}}')
            self.assertEqual(engine.load_presets(path),
                             {"size": {"ok": {"width": 100, "height": 200}}, "camera": {}, "lights": {}})
            for bad in ("{", "[]", "3"):
                with open(path, "w") as f:
                    f.write(bad)
                self.assertEqual(engine.load_presets(path), {"size": {}, "camera": {}, "lights": {}})


def write_png(path, width, height, pixels, method=0):
    """An RGBA PNG file, with every row filtered by this method."""
    stride, above, rows = width * 4, bytes(width * 4), b""
    for y in range(height):
        line = pixels[y * stride:(y + 1) * stride]
        row = bytearray()
        for i, value in enumerate(line):
            a, c = (line[i - 4], above[i - 4]) if i >= 4 else (0, 0)
            b = above[i]
            nearest = min((a, b, c), key=lambda v: abs(a + b - c - v))
            row.append((value - (0, a, b, (a + b) // 2, nearest)[method]) & 255)
        rows += bytes((method,)) + row
        above = line
    with open(path, "wb") as f:
        f.write(animation.SIGNATURE + animation._chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
                animation._chunk(b"IDAT", zlib.compress(rows)) + animation._chunk(b"IEND", b""))


def read_lzw(data):
    """The pixels in GIF image data, read the way browsers do."""
    at, stream = 1, b""
    while data[at]:
        stream += data[at + 1:at + 1 + data[at]]
        at += data[at] + 1
    bits, held, at, out, size, table, last = 0, 0, 0, b"", 9, [], None
    while True:
        while held < size:
            bits |= stream[at] << held
            at, held = at + 1, held + 8
        code = bits & ((1 << size) - 1)
        bits, held = bits >> size, held - size
        if code == 257:
            return out
        if code == 256:
            size, table, last = 9, [bytes((i,)) for i in range(256)] + [b"", b""], None
            continue
        word = table[code] if code < len(table) else last + last[:1]
        if last is not None and len(table) < 4096:
            table.append(last + word[:1])
        if len(table) == 1 << size and size < 12:
            size += 1
        out, last = out + word, word


class Animation(unittest.TestCase):
    def test_lzw(self):
        value, noise = 1, bytearray()
        for _ in range(20000):  # enough to fill the code table several times
            value = value * 1103515245 + 12345 & 0x7fffffff
            noise.append(value >> 16 & 255)
        # Every short length, so that the end falls on each change of the code size.
        for data in [bytes(noise), b"\7" * 9000] + [bytes(noise[:n]) for n in list(range(1, 1100)) + list(range(3800, 3900))]:
            self.assertEqual(read_lzw(animation.lzw(data)), data)

    def test_reads_every_png_filter(self):
        pixels = bytes((x * 37 + x * x) & 255 for x in range(7 * 5 * 4))
        with tempfile.TemporaryDirectory() as d:
            for method in range(5):
                path = os.path.join(d, "a.png")
                write_png(path, 7, 5, pixels, method)
                self.assertEqual(animation.read_png(path), (7, 5, 4, pixels))

    def test_files(self):
        red, clear = b"\xf0\x10\x10\xff", b"\0\0\0\0"
        with tempfile.TemporaryDirectory() as d:
            paths = [os.path.join(d, "%d.png" % n) for n in range(3)]
            for n, path in enumerate(paths):
                write_png(path, 3, 2, red * n + clear * (6 - n))
            out = os.path.join(d, "o")
            animation.write_apng(paths, out, 100)
            with open(out, "rb") as f:
                chunks = list(animation._chunks(f.read()))
            self.assertEqual([k for k, _ in chunks],
                             [b"IHDR", b"acTL", b"fcTL", b"IDAT", b"fcTL", b"fdAT", b"fcTL", b"fdAT", b"IEND"])
            self.assertEqual([struct.unpack(">I", b[:4])[0] for k, b in chunks if k in (b"fcTL", b"fdAT")], list(range(5)))
            animation.write_gif(paths, out, 100)
            with open(out, "rb") as f:
                data = f.read()
            self.assertEqual(data[:10], b"GIF89a\3\0\2\0")
            frames = data.split(b"\x21\xf9\x04\x09\x0a\0\xff\0\x2c\0\0\0\0\3\0\2\0\0")[1:]
            self.assertEqual([read_lzw(f) for f in frames], [b"\0" * n + b"\xff" * (6 - n) for n in range(3)])


class Pads(unittest.TestCase):
    def test_pads_are_placed_and_paste_is_found(self):
        board = """(kicad_pcb
\t(footprint "R"
\t\t(layer "F.Cu")
\t\t(at 100 50 90)
\t\t(property "Reference" "R1"
\t\t\t(at 9 9 0)
\t\t)
\t\t(pad "1" smd roundrect
\t\t\t(at 1 0 90)
\t\t\t(layers "F.Cu" "F.Mask" "F.Paste")
\t\t)
\t\t(pad "2" thru_hole circle
\t\t\t(at 0 2)
\t\t\t(layers "*.Cu" "*.Mask")
\t\t)
\t)
\t(via
\t\t(at 1 1)
\t\t(layers "F.Cu" "B.Cu")
\t)
)
"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.kicad_pcb")
            with open(path, "w") as f:
                f.write(board)
            found = [(round(x, 3), round(y, 3), front, paste) for x, y, front, paste in gpu.read_pads(path)]
        self.assertEqual(found, [(100, 49, True, True), (102, 50, True, False), (102, 50, False, False)])


class Lights(unittest.TestCase):
    def test_every_setup_works_from_both_sides(self):
        for setup in engine.LIGHTING.values():
            for below in (False, True):
                found = gpu.lights(dict(engine.defaults(), lights=setup), below)
                self.assertEqual(len(found), 7)
                self.assertTrue(all(c >= 0 for _, rgb in found for c in rgb))
        dark = {k: (0, "#ffffff") for k in ("top", "side", "camera", "bottom")}
        found = gpu.lights(dict(engine.defaults(), lights=dict(dark, elevation=0)), False)
        self.assertEqual(sum(sum(rgb) for _, rgb in found), 0)


class Camera(unittest.TestCase):
    def project(self, point, **changes):
        s = dict(engine.defaults(), rotate_x=0, rotate_z=0, zoom=100, **changes)
        m = gpu.multiply(*gpu.camera(s, (0, 0, 0), 1, 2))
        x, y, _, w = [sum(m[col * 4 + row] * v for col, v in enumerate(point + (1,))) for row in range(4)]
        return x / w, y / w

    def test_centre_and_directions(self):
        for perspective in (True, False):
            self.assertEqual(self.project((0, 0, 0), perspective=perspective), (0, 0))
            x, y = self.project((1, 0, 1), perspective=perspective)  # right and down on the board
            self.assertGreater(x, 0)
            self.assertLess(y, 0)
            self.assertAlmostEqual(y / x, -2)  # aspect 2:1
        self.assertLess(self.project((1, 0, 0), side="bottom")[0], 0)

    def test_cinematic_move(self):
        s = dict(engine.defaults(), zoom=60, turn_zoom=200)
        view = lambda part, **changes: [gpu.cinematic(dict(s, **changes), part)[k] for k in ("zoom", "rotate_x")]
        self.assertEqual(view(0), [60, -45])
        for part, zoom, tilt in ((0.5, 120, -57), (1, 60, -45)):
            self.assertAlmostEqual(view(part)[0], zoom)
            self.assertAlmostEqual(view(part)[1], tilt)
        # Slow at both ends, so that a loop has no jerk.
        self.assertLess(view(0.01)[0] - 60, 0.1)
        self.assertAlmostEqual(view(0.5, zoom=200)[0], 300)
        self.assertEqual(view(0.5, rotate_x=-80)[1], -80)


@unittest.skipIf(os.name == "nt", "uses a shell script")
class Jobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = os.path.join(self.dir.name, "o.png")
        with open(self.out, "w") as f:
            f.write("old")

    def cli(self, body):
        cli = os.path.join(self.dir.name, "cli")
        with open(cli, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(cli, os.stat(cli).st_mode | stat.S_IXUSR)
        return cli

    def job(self, body):
        cli = self.cli(body)
        return engine.Job(engine.defaults(), "b", self.out, cli=cli,
                          crop=lambda src, dst, w, h: shutil.copy(src, dst))

    def check(self, content):
        with open(self.out) as f:
            self.assertEqual(f.read().strip(), content)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["cli", "o.png"])

    def test_success_replaces_and_reports_progress(self):
        seen = []
        self.job('echo "Rendering: 40 %"; echo new > "$4"').run(seen.append)
        self.assertEqual(seen, [40])
        self.check("new")

    def test_failure_keeps_old_picture(self):
        with self.assertRaisesRegex(engine.RenderError, "broken"):
            self.job('echo half > "$4"; echo broken; exit 3').run()
        self.check("old")

    def test_cancel_keeps_old_picture(self):
        job = self.job('echo half > "$4"; echo "Rendering: 1 %"; exec sleep 30')
        started = time.time()
        with self.assertRaises(engine.Cancelled):
            job.run(lambda p: job.cancel())
        self.assertLess(time.time() - started, 5)
        self.check("old")

    def turntable(self, body, ext=".gif"):
        cli = self.cli(body)
        frame = os.path.join(self.dir.name, "frame")
        write_png(frame, 2, 2, b"\x40\x80\x40\xff" * 4)
        settings = dict(engine.defaults(), turn_frames=24)
        return engine.Turntable(settings, "b", os.path.join(self.dir.name, "t" + ext),
                                cli=cli,
                                crop=lambda src, dst, w, h: shutil.copy(src, dst))

    def test_turntable(self):
        copy = 'echo "$@" >> "$(dirname "$0")/log"; cp "$(dirname "$0")/frame" "$4"'
        for ext, start in ((".gif", b"GIF89a"), (".png", animation.SIGNATURE)):
            seen = []
            with open(self.turntable(copy, ext).run(seen.append), "rb") as f:
                self.assertTrue(f.read().startswith(start))
            self.assertEqual(max(seen), 100)
        with open(os.path.join(self.dir.name, "log")) as f:
            angles = {line.split("--rotate ")[1].split()[0] for line in f}
        self.assertEqual(angles, {"315,0,%d" % (15 * n) for n in range(24)})
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["cli", "frame", "log", "o.png", "t.gif", "t.png"])

    def test_turntable_failure_and_cancel_leave_nothing(self):
        with self.assertRaisesRegex(engine.RenderError, "broken"):
            self.turntable('echo broken; exit 3').run()
        job = self.turntable("exec sleep 30")
        threading.Timer(0.3, job.cancel).start()
        started = time.time()
        with self.assertRaises(engine.Cancelled):
            job.run()
        self.assertLess(time.time() - started, 5)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["cli", "frame", "o.png"])

    def blender_job(self, body, ext=".mp4", export='echo glb > "${11}"', **changes):
        blender = os.path.join(self.dir.name, "blender")
        with open(blender, "w") as f:
            f.write("#!/bin/sh\nfor last; do scene=$old; old=$last; done\n" + body)
        os.chmod(blender, 0o755)
        return engine.BlenderJob(dict(engine.defaults(), **changes), "b", os.path.join(self.dir.name, "m" + ext),
                                 cli=self.cli(export), blender=blender)

    def test_blender(self):
        seen = []
        job = self.blender_job('cp "$scene" "$(dirname "$0")/scene"; echo "Rendering: 40 %"; echo new > "$last"',
                               width=1000, height=333, turn_seconds=2)
        with open(job.run(seen.append)) as f:
            self.assertEqual(f.read(), "new\n")
        self.assertEqual(seen, [40])
        with open(os.path.join(self.dir.name, "scene")) as f:
            scene = json.load(f)
        self.assertEqual((scene["width"], scene["height"], scene["frames"]), (640, 212, 48))
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["blender", "cli", "m.mp4", "o.png", "scene"])

    def test_blender_failure_and_cancel_leave_nothing(self):
        with self.assertRaisesRegex(engine.RenderError, "broken"):
            self.blender_job("echo broken; exit 3", ".png").run()
        for body, export in (("exec sleep 30", 'echo glb > "${11}"'), ("", "exec sleep 30")):
            job = self.blender_job(body, export=export)
            threading.Timer(0.3, job.cancel).start()
            started = time.time()
            with self.assertRaises(engine.Cancelled):
                job.run()
            self.assertLess(time.time() - started, 5)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["blender", "cli", "o.png"])


if __name__ == "__main__":
    unittest.main()
