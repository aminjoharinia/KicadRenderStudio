# KicadRenderStudio

A PCB Editor toolbar button that renders the board with KiCad's own raytracer at
any size up to 8192 x 8192, with a live preview.

![The Studio Render window: live preview of a board on the left, image, camera and light settings on the right](docs/screenshot.webp)

No need to change your screen resolution or stretch the 3D viewer across a big monitor
to get a sharp picture: KiCad's own "Export Current View" saves only as many pixels as
the window has, while this renders at the size you type in, even on a small laptop screen.

- Size presets (Full HD to 8K, square, portrait) or any custom size
- Camera presets; drag the preview to orbit, middle or right drag to move the board, scroll to zoom, drawn live on the GPU
- Brightness and colour for the top, side, camera and bottom lights, plus side light height
- Front or back of the board, or both in one go at a matching angle (`name.png` and `name-back.png`)
- Opens in a live preview that looks like KiCad's 3D viewer and never waits for the raytracer
  (about 6 s to load a board the first time, then at once while KiCad stays open)
- The preview has its own quality setting, so it stays quick when the image is set to High
- Transparent background, floor with shadows, PNG or JPEG

## Requirements

- KiCad 9 or 10, on macOS, Windows or Linux
- Nothing else: it uses the Python, wxPython and `kicad-cli` that come with KiCad

## Install

Download `KicadRenderStudio-<version>.zip` from the
[latest release](https://github.com/aminjoharinia/KicadRenderStudio/releases/latest) and keep
it zipped. In KiCad's main window open **Plugin and Content Manager**, choose
**Install from File...** and pick the ZIP. "Studio Render" is then in the PCB Editor's
toolbar; if it is not, use **Tools > External Plugins > Refresh Plugins**.

### From the source code

Use this to change the code or to follow the newest version. Do not combine it with the
package above, or the button shows up twice.

Get the code, with `git clone https://github.com/AminJoharinia/KicadRenderStudio.git`
or **Code > Download ZIP** on GitHub (unzip it). Then put the `studio_render` folder in
KiCad's plugin folder, either with the install script or by hand.

**macOS and Linux**

    cd KicadRenderStudio
    ./install.sh          # or ./install.sh 9.0 for KiCad 9

**Windows** (PowerShell)

    cd KicadRenderStudio
    powershell -ExecutionPolicy Bypass -File install.ps1          # or ... install.ps1 9.0

The scripts link the folder instead of copying it, so a `git pull` updates the plugin.
Keep the downloaded folder where it is.

**By hand**: copy the `studio_render` folder into the plugin folder for your system
(use `9.0` for KiCad 9). In the PCB Editor, **Tools > External Plugins > Open Plugin
Directory** opens it.

| System | Plugin folder |
| --- | --- |
| macOS | `~/Documents/KiCad/10.0/scripting/plugins` |
| Windows | `%USERPROFILE%\Documents\KiCad\10.0\scripting\plugins` |
| Linux | `~/.local/share/kicad/10.0/scripting/plugins` |
| Linux (Flatpak) | `~/.var/app/org.kicad.KiCad/data/kicad/10.0/scripting/plugins` |

Then, in the PCB Editor: **Tools > External Plugins > Refresh Plugins**. The plugin shows
up as "Studio Render" in the toolbar.

Tested on macOS. Windows and Linux use the same code paths for finding `kicad-cli` and
OpenGL, but have not been tested yet; reports are welcome.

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

- `tests/render_board.py`: renders a small board with the installed KiCad
- `packaging/build.py`: builds the ZIP for the Plugin and Content Manager in `dist/`

GitHub runs the tests on macOS, Windows and Linux, and renders with KiCad 9 and 10 on Linux.

To make a release, set the new version in `packaging/metadata.json`, commit it, and push a
tag with the same version, such as `v1.0.0`. The release gets the ZIP and the
`metadata.json` to submit to [KiCad's repository](https://gitlab.com/kicad/addons/metadata).

## License

MIT, see [LICENSE](LICENSE).
