import json, os, sys, tempfile, unittest, zipfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packaging"))
import build


class Package(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.zip, self.submit = build.build(self.dir.name)

    def test_layout_is_what_kicad_asks_for(self):
        with zipfile.ZipFile(self.zip) as package:
            self.assertEqual(sorted(package.namelist()), [
                "metadata.json", "plugins/__init__.py", "plugins/animation.py", "plugins/blender_scene.py", "plugins/engine.py", "plugins/gpu.py",
                "plugins/icon.png", "plugins/window.py", "resources/icon.png"])
            for name, size in (("resources/icon.png", 64), ("plugins/icon.png", 24)):
                header = package.read(name)[16:24]
                self.assertEqual((int.from_bytes(header[:4], "big"), int.from_bytes(header[4:], "big")), (size, size))
            inside = json.loads(package.read("metadata.json"))
        self.assertFalse([key for key in inside["versions"][0] if key.startswith("download_")])
        self.assertLessEqual(len(inside["description"]), 150)
        self.assertLessEqual(len(inside["description_full"]), 1000)
        self.assertLessEqual(len(inside["identifier"]), 50)

    def test_same_files_give_the_same_checksum(self):
        with open(self.submit, encoding="utf-8") as f:
            first = f.read()
        build.build(self.dir.name)
        with open(self.submit, encoding="utf-8") as f:
            self.assertEqual(f.read(), first)

    def test_wrong_tag_is_refused(self):
        with self.assertRaises(SystemExit):
            build.build(self.dir.name, "v0.0.0")


if __name__ == "__main__":
    unittest.main()
