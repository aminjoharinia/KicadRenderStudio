"""Renders a small board with the real kicad-cli. Needs KiCad, but no screen.

Checks what the plugin relies on and KiCad does not document: the picture size it returns,
the settings that "fast" and "high" are made of, and the layout of the exported GLB file.
"""
import os, struct, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "studio_render"))
import engine
import gpu

BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(generator_version "9.0")
\t(general
\t\t(thickness 1.6)
\t)
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(13 "F.Paste" user)
\t\t(5 "F.SilkS" user)
\t\t(1 "F.Mask" user)
\t\t(3 "B.Mask" user)
\t\t(25 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(footprint "R"
\t\t(layer "F.Cu")
\t\t(at 110 105)
\t\t(pad "1" smd rect
\t\t\t(at 0 0)
\t\t\t(size 3 3)
\t\t\t(layers "F.Cu" "F.Mask" "F.Paste")
\t\t)
\t)
\t(gr_rect
\t\t(start 100 100)
\t\t(end 130 120)
\t\t(stroke
\t\t\t(width 0.1)
\t\t\t(type default)
\t\t)
\t\t(fill no)
\t\t(layer "Edge.Cuts")
\t)
)
"""


def main():
    cli = engine.find_cli()
    version = subprocess.run([cli, "version"], capture_output=True, text=True, check=True).stdout.strip()
    print("KiCad", version)
    with tempfile.TemporaryDirectory() as folder:
        board = os.path.join(folder, "board.kicad_pcb")
        with open(board, "w") as f:
            f.write(BOARD)
        config = os.path.join(folder, ".".join(version.split(".")[:2]))
        os.mkdir(config)
        size = 640, 360
        expected = tuple(engine.returned_size(v) for v in engine.padded(*size)[:2])

        def check_size(raw, output, width, height):  # in place of crop_image, which needs wx
            with open(raw, "rb") as f:
                header = f.read(24)
            found = struct.unpack(">II", header[16:24])
            if found != expected:
                raise SystemExit("KiCad returned %s pixels instead of %s." % (found, expected))
            os.replace(raw, output)

        for quality, floor in (("basic", False), ("fast", False), ("fast", True), ("high", False), ("high", True)):
            settings = dict(engine.defaults(), quality=quality, floor=floor, pan_x=-3)
            copy = os.path.join(folder, "%s-%d" % (quality, floor))
            if engine.uses_viewer_config(settings):
                env = engine.viewer_config(config, copy, getattr(engine, quality.upper()), floor)
            else:
                env = engine.private_config(config, copy)
            started = time.time()
            output = os.path.join(folder, "out.png")
            engine.Job(settings, board, output, size=size, env=env, crop=check_size).run()
            print("rendered %s%s in %.1f s" % (quality, " with floor" if floor else "", time.time() - started))

        glb = os.path.join(folder, "board.glb")
        engine.MeshExport(board, glb, env=engine.private_config(config, os.path.join(folder, "mesh"))).run()
        pads = gpu.read_pads(board)
        mesh = gpu.Mesh(glb, pads)
        side = gpu.BOARD_UNITS / mesh.scale * 1000
        if len(pads) != 1 or abs(side - 30) > 0.5:
            raise SystemExit("The live view got %d pads and a %.1f mm board." % (len(pads), side))
        print("exported for the live view: %d triangles" % (sum(len(p[2]) for p in mesh.parts) // 3))


if __name__ == "__main__":
    main()
