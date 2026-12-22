"""Builds the package for KiCad's Plugin and Content Manager. Needs only Python 3.9+.

    python3 packaging/build.py            # writes to dist/
    python3 packaging/build.py v1.0.0     # also checks that the version is 1.0.0

dist/ gets the ZIP file, which "Install from File..." accepts, and the metadata.json to
submit to KiCad's official repository. That one also has the ZIP's address and checksum.
"""
import hashlib
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASES = "https://github.com/aminjoharinia/KicadRenderStudio/releases/download"


def contents():
    """{name in the ZIP: file}. KiCad does not allow unrelated files."""
    plugin = os.path.join(ROOT, "studio_render")
    files = {"plugins/" + name: os.path.join(plugin, name)
             for name in os.listdir(plugin) if name.endswith((".py", ".png"))}
    files["resources/icon.png"] = os.path.join(ROOT, "packaging", "icon.png")
    files["metadata.json"] = os.path.join(ROOT, "packaging", "metadata.json")
    return files


def build(folder, tag=None):
    with open(os.path.join(ROOT, "packaging", "metadata.json"), encoding="utf-8") as f:
        metadata = json.load(f)
    release, = metadata["versions"]
    version = release["version"]
    if tag and tag != "v" + version:
        raise SystemExit("The tag is %s, but packaging/metadata.json has version %s." % (tag, version))
    os.makedirs(folder, exist_ok=True)
    name = "KicadRenderStudio-%s.zip" % version
    path = os.path.join(folder, name)
    size = 0
    with zipfile.ZipFile(path, "w") as package:
        for inside, source in sorted(contents().items()):
            with open(source, "rb") as f:
                data = f.read()
            size += len(data)
            # A fixed date and mode, so that the same files always give the same checksum.
            entry = zipfile.ZipInfo(inside, (2026, 1, 1, 0, 0, 0))
            entry.create_system, entry.external_attr = 3, 0o644 << 16
            package.writestr(entry, data, zipfile.ZIP_DEFLATED)
    with open(path, "rb") as f:
        data = f.read()
    release.update(download_url="%s/v%s/%s" % (RELEASES, version, name),
                   download_sha256=hashlib.sha256(data).hexdigest(),
                   download_size=len(data), install_size=size)
    submit = os.path.join(folder, "metadata.json")
    with open(submit, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)
        f.write("\n")
    return path, submit


if __name__ == "__main__":
    for written in build(os.path.join(ROOT, "dist"), *sys.argv[1:2]):
        print(written)
