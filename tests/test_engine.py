import json, os, shutil, stat, sys, tempfile, threading, time, unittest
# Import engine alone: the package's __init__ needs a running KiCad.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "studio_render"))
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
                        '{"quality": []}', '{"lights": {"top": ["35", "#ffffff"]}}',
                        '{"lights": {"elevation": null}}'):
                with open(path, "w") as f:
                    f.write(bad)
                self.assertEqual(engine.load_settings(path), engine.defaults(), bad)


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


@unittest.skipIf(os.name == "nt", "uses a shell script")
class Jobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = os.path.join(self.dir.name, "o.png")
        with open(self.out, "w") as f:
            f.write("old")

    def job(self, body):
        cli = os.path.join(self.dir.name, "cli")
        with open(cli, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(cli, os.stat(cli).st_mode | stat.S_IXUSR)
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


if __name__ == "__main__":
    unittest.main()
