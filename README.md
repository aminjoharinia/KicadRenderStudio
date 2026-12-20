# KicadRenderStudio

A PCB Editor toolbar button that renders the board with KiCad's own raytracer at
any size up to 8192 x 8192, with a live preview.

- Size presets (Full HD to 8K, square, portrait) or any custom size
- Camera presets; drag the preview to orbit, middle or right drag to move the board, scroll to zoom, drawn live on the GPU
- Brightness and colour for the top, side, camera and bottom lights, plus side light height
- Front or back of the board, or both in one go at a matching angle (`name.png` and `name-back.png`)
- Opens in a live preview that looks like KiCad's 3D viewer and never waits for the raytracer
  (about 6 s to load a board the first time, then at once while KiCad stays open)
- The preview has its own quality setting, so it stays quick when the image is set to High
- Transparent background, floor with shadows, PNG or JPEG

## Requirements

- KiCad 9 or newer
- macOS (the installer and the timings below are for macOS; other systems are untested)

## Install (macOS)

    git clone https://github.com/AminJoharinia/KicadRenderStudio.git
    cd KicadRenderStudio
    ./install.sh          # or ./install.sh 9.0

The plugin shows up as "Studio Render" in the PCB Editor toolbar.

Then in the PCB Editor: Tools > External Plugins > Refresh Plugins.

## Speed

KiCad's raytracer runs on the CPU only. Times for one 79 x 78 mm board on an M4 Pro:

| Quality | 4K | Preview |
| --- | --- | --- |
| Fast (default) | 3.8 s | 0.9 s |
| Fast, with floor | 10.4 s | 1.2 s |
| High | 5.5 s | 1.0 s |
| High, with floor | 21.2 s | 1.7 s |

Previews are drawn at full Retina resolution, which takes about 0.4 s longer than the
times above.

While the camera or lights change, the preview shows a simpler picture drawn by the GPU.
It follows the light settings, but has no shadows or reflections. The raytraced preview replaces it when you stop. The GPU view is
ready a few seconds after the window opens, and is refreshed when the board is saved.

## Limits

- It renders the board as last saved, so save before rendering.
- Single lights cannot be placed freely: `kicad-cli` always replaces the raytracer's
  light positions with its own four-sided setup.

## Code

- `studio_render/engine.py`: presets, settings, and running `kicad-cli`
- `studio_render/gpu.py`: the live view (OpenGL) and its copy of KiCad's camera
- `studio_render/window.py`: the window
- `tests/test_engine.py`: run with any Python 3.9+, no extra packages:

      python3 tests/test_engine.py

## License

MIT, see [LICENSE](LICENSE).
