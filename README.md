# KicadRenderStudio

A PCB Editor toolbar button that renders the board with KiCad's own raytracer at
any size up to 8192 x 8192, with a live preview.

![The Studio Render window: live preview of a board on the left, image, camera and light settings on the right](docs/screenshot.webp)

https://github.com/user-attachments/assets/f5741155-de3a-4a5c-a5f6-647494519c76

A cinematic turntable of a real board, made with this plugin and Blender. If you see only a link
above, the movie is also in [docs/cinematic.mp4](docs/cinematic.mp4).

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
- Transparent background or any colour, floor with shadows, PNG or JPEG
- Your own named presets for size, camera and lights: the **…** button beside each list
- Turntable: one full turn of the board as an animated GIF or PNG
- With [Blender](https://www.blender.org) installed: more realistic pictures, and MP4 movies with an
  optional cinematic camera

Every option is explained in [All options](#all-options).

## Requirements

- KiCad 9 or 10, on macOS, Windows or Linux
- Nothing else: it uses the Python, wxPython and `kicad-cli` that come with KiCad
- Optional: Blender 5, for Blender pictures and MP4 movies. Tested with Blender 5.3 on macOS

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

## How to use it

1. Save the board, then click **Studio Render** in the PCB Editor's toolbar.
2. Drag the board in the preview until it looks right.
3. Choose the size, renderer and background in the **Image** card.
4. Click **Render and save...** for a still picture, or **Save turntable...** for an animation or movie.

The picture is saved wherever you choose, next to the board file by default. While it renders you can
follow the progress and press **Cancel**; a cancelled render never damages an existing file.
With **Open when finished** ticked, as it is by default, the picture, animation or movie then opens in your
usual app for such files. You can still change this while it renders.
All settings are remembered for the next time. **Reset** brings back the defaults, and keeps your presets.

![The same board rendered in Blender, on the studio floor](docs/blender.webp)

## All options

### Preview

| Option | What it does |
| --- | --- |
| Left drag | Turns and tilts the board |
| Middle or right drag | Moves the board in the picture |
| Scroll | Zooms |
| **Front / Back** | Shows the other side of the board from the matching angle |
| **Live, like KiCad** | The default. A fast picture drawn by the graphics card, without shadows and reflections |
| **Fast preview**, **Draft preview** | Replaces the live view by a raytraced picture each time you stop moving |
| **Image quality** | The same, with the quality chosen for the image |

The preview is always made by KiCad, also when Blender is the renderer. The framing is the same, but
Blender's colours, shadows and floor only show in the saved picture. For a quick look at those, render
a small size with **Draft** quality.

### Image

| Option | What it does |
| --- | --- |
| **Size** | Ready-made sizes: Full HD, 4K, 8K, four squares and a portrait |
| **Pixels** | Any width and height from 64 to 8192 |
| **Renderer** | **KiCad**: quick, looks like the 3D viewer. **Blender**: realistic light and materials, if [Blender](#blender) is installed |
| **Quality** | See the next table |
| **Background** | **Transparent** (PNG only; a JPEG is filled instead), **Filled**, or **Colour** with the colour box beside it |
| **Floor with shadows** | A floor below the board that catches its shadow. Much slower in KiCad |
| **Use board stackup colours** | Uses the solder mask and other colours from Board Setup. KiCad renderer only |
| **Also render the back** (or front) | Saves a second picture of the other side at the matching angle, as `name-back.png` or `name-front.png` |

| Quality | KiCad | Blender, rays per pixel (still / movie) |
| --- | --- | --- |
| **Draft** | KiCad's basic quality | 48 / 24 |
| **Fast** | All effects, with fewer rays. The default | 96 / 48 |
| **High** | All effects, with more rays | 256 / 128 |
| **Same as 3D viewer** | The raytracing options set in KiCad's 3D viewer. The floor is set there too | 96 / 48 |

| Background | KiCad | Blender |
| --- | --- | --- |
| **Transparent** | See-through | See-through. With the floor option, only the shadow is added |
| **Filled** | KiCad's blue-grey gradient | A grey studio floor with shadows |
| **Colour** | Exactly your colour | A studio floor in your colour, which the lights make lighter or darker |

### Camera

| Option | What it does |
| --- | --- |
| **View** | Ready-made views: isometric from two corners, top, top tilted, a low hero shot, bottom, bottom tilted |
| **Tilt** | 0 looks straight at the board; towards -90 the camera gets lower |
| **Turn** | Turns the board, from -180 to 180 degrees |
| **Zoom %** | 20 to 300 |
| **Left / right**, **Up / down** | Moves the board in the picture |
| **Perspective** | On: near parts look larger, as in a photo. Off: a technical view without vanishing points |

### Lights

| Option | What it does |
| --- | --- |
| **Setup** | Ready-made lighting: Studio soft, Dramatic, Warm, Cool, Flat |
| **Top**, **Bottom** | Light from straight above and below the board |
| **Sides** | Four lights around the board. More of this and less **Top** gives stronger shapes |
| **Camera** | Light from where you look. Fills dark areas, but makes the picture flatter |
| **Side height** | 0 is level with the board, for long shadows; 90 is straight above |

Each light has a brightness from 0 to 100, and a colour box beside it.

### Your own presets

The **…** button beside **Size**, **View** and **Setup** saves the current values under a name, or deletes
the preset you have selected. Your presets are in the same list as the ready-made ones. A **View** preset
keeps the side, tilt, turn, zoom, position and perspective; a **Setup** preset keeps all lights.

They are stored in `presets.json`, which you can copy to another computer:

| System | Folder |
| --- | --- |
| macOS | `~/Library/Application Support/kicad-studio-render` |
| Windows | `%APPDATA%\kicad-studio-render` |
| Linux | `~/.config/kicad-studio-render` |

### Turntable

One full turn of the board, starting from the current view, with the lights, quality and background you
chose. The corners swing outwards as the board turns, so leave some room around it.

| Option | What it does |
| --- | --- |
| **Longest side** | 480 to 3840 pixels. The shape follows the size in the **Image** card |
| **Frames** | GIF and PNG only: 24, 36 or 72 pictures for the turn. More is smoother |
| **Seconds** | The time for one turn, 1 to 60. More is slower and calmer |
| **Movie** | MP4 only: **Simple turn**, or **Cinematic, zooms in and out** |
| **Zoom in %** | Cinematic only: how close the camera gets. 100 is no zoom, 180 the default |
| **Save turntable...** | Asks for the file. The type you choose there decides the format: |

| Format | Made by | Quality |
| --- | --- | --- |
| GIF (`.gif`) | KiCad | 256 colours with some grain, hard transparent edges. Works everywhere |
| Animated PNG (`.png`) | KiCad | The same as a still picture, with smooth transparent edges. Larger; some apps show only the first frame |
| MP4 movie (`.mp4`) | Blender | Realistic, 24 frames per second. Never transparent: it always shows the studio floor |

**Cinematic** turns the board at a steady speed while the camera glides closer and lower, then back, with a
light blur in front of and behind the middle of the board. It ends where it starts, so it loops.

To make a movie like the one at the top: **Movie** Cinematic, **Seconds** 16, **Longest side** 1280,
**Zoom %** 80 and **Background** Filled. Use **Draft** quality to try things out, then **Fast** for the final one.

## Blender

Blender is optional. Install version 5 from [blender.org](https://www.blender.org) in its usual place, and
open Studio Render again. The plugin runs it in the background, with the same camera, lights and size.
It uses the graphics card if Blender supports it.

KiCad's 3D export has no real materials, so the plugin guesses metal and plastic from the colours. An
unusual part may look wrong.

## Speed

Times for one 79 x 78 mm board on an M4 Pro.

KiCad's raytracer runs on the CPU only:

| Quality | 4K | Preview |
| --- | --- | --- |
| Fast (default) | 3.8 s | 0.9 s |
| Fast, with floor | 10.4 s | 1.2 s |
| High | 5.5 s | 1.0 s |
| High, with floor | 21.2 s | 1.7 s |

Previews are drawn at full Retina resolution, which takes about 0.4 s longer. The live view is ready a
few seconds after the window opens, and is refreshed when the board is saved.

| Animation or movie | Time |
| --- | --- |
| Animated PNG, 36 frames of 640 x 360 | 12 s |
| GIF, 36 frames of 640 x 360 | 18 s |
| Blender still, 1920 x 1080, Fast | 11 s |
| Cinematic movie, 16 s, 1280 x 720, Draft | about 7 min |
| Cinematic movie, 16 s, 1280 x 720, Fast | about 11 min |

The movie times are estimated from shorter tests. The first render after installing Blender takes about
30 s longer.

## Limits

- It renders the board as last saved, so save before rendering.
- Single lights cannot be placed freely: `kicad-cli` always replaces the raytracer's
  light positions with its own four-sided setup.

## Code

- `studio_render/engine.py`: presets, settings, and running `kicad-cli`
- `studio_render/animation.py`: writes the animated GIF and PNG files
- `studio_render/blender_scene.py`: the scene and materials, run inside Blender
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
