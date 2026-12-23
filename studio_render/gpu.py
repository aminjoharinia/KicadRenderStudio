"""Draws the board on the GPU while the camera moves.

The board comes from `kicad-cli pcb export glb`. Drawing uses plain OpenGL 1.1
through ctypes, because KiCad's Python has no OpenGL package.
"""
import array
import ctypes
import ctypes.util
import json
import math
import os
import re
import struct
import sys

# How KiCad's 3D camera works, measured by comparing with kicad-cli pictures.
BOARD_UNITS = 8.0      # the longest board side, in camera units
DISTANCE = 10.0        # camera distance at zoom 1
MIN_ZOOM = 0.3125
PAN_UNITS = 0.625      # camera units per --pan step
HALF_VIEW = math.tan(math.radians(22.5))

# Board colours that make the live view look like KiCad's pictures. The GLB file has one
# grey for all copper. COVERED is copper as seen through the solder mask.
COVERED, GOLD, PASTE = (0.9, 0.45, 0.2, 1), (0.8, 0.6, 0.2, 1), (0.6, 0.6, 0.6, 1)
BODY = (0.15, 0.15, 0.11, 1)
MASK_ALPHA = 0.75
CHECKER = (88, 90, 94), (74, 76, 80)
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def multiply(a, b):
    """a x b for 4x4 matrices stored by column, as OpenGL does."""
    return [sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
            for col in range(4) for row in range(4)]


def _node_matrix(node):
    if "matrix" in node:
        return node["matrix"]
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    tx, ty, tz = node.get("translation", (0, 0, 0))
    return [(1 - 2 * (y * y + z * z)) * sx, 2 * (x * y + z * w) * sx, 2 * (x * z - y * w) * sx, 0,
            2 * (x * y - z * w) * sy, (1 - 2 * (x * x + z * z)) * sy, 2 * (y * z + x * w) * sy, 0,
            2 * (x * z + y * w) * sz, 2 * (y * z - x * w) * sz, (1 - 2 * (x * x + y * y)) * sz, 0,
            tx, ty, tz, 1]


def read_pads(path):
    """[(x, y, on the front, has solder paste)] in mm, from a .kicad_pcb file.

    Only reads KiCad's own one-item-per-line layout. Anything else gives no pads.
    """
    pads, origin, pad = [], None, None
    place = re.compile(r"(\t+)\(at (\S+) (\S+?)(?: (\S+?))?\)\s*$")
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("\t("):
                origin = pad = None
                inside = line.startswith("\t(footprint ")
            elif line.startswith("\t\t(") and not line.startswith("\t\t(at "):
                pad = [] if inside and line.startswith("\t\t(pad ") else None
            elif line.startswith(("\t\t(at ", "\t\t\t(at ")):
                found = place.match(line)
                if not found:
                    continue
                x, y, angle = (float(v or 0) for v in found.groups()[1:])
                if len(found.group(1)) == 2:
                    if inside:
                        origin = x, y, math.radians(angle)
                elif pad is not None and origin:
                    ox, oy, a = origin
                    pad = [ox + x * math.cos(a) + y * math.sin(a), oy - x * math.sin(a) + y * math.cos(a)]
            elif pad and line.startswith("\t\t\t(layers "):
                for front, letter in ((True, "F"), (False, "B")):
                    if '"%s.Cu"' % letter in line or '"*.Cu"' in line:
                        pads.append((pad[0], pad[1], front, '"%s.Paste"' % letter in line))
                pad = None
    return pads


class Mesh:
    """A GLB file as a few large triangle lists: parts = [(matrix, colour, indices)]."""

    def __init__(self, path, pads=()):
        pasted = {}
        for x, y, front, paste in pads:
            if paste:
                pasted.setdefault((int(x), int(y), front), []).append((x, y))

        def open_colour(points):
            """Colour of a copper face where the mask leaves it open."""
            if not pads:
                return PASTE
            x0, x1 = min(points[0::3]) * 1000, max(points[0::3]) * 1000
            y0, y1 = min(points[2::3]) * 1000, max(points[2::3]) * 1000
            front = max(points[1::3]) > 0.0007
            if x1 - x0 < 20 and y1 - y0 < 20:
                for cell_x in range(int(x0), int(x1) + 1):
                    for cell_y in range(int(y0), int(y1) + 1):
                        for x, y in pasted.get((cell_x, cell_y, front), ()):
                            if x0 <= x <= x1 and y0 <= y <= y1:
                                return PASTE
            return GOLD

        with open(path, "rb") as f:
            data = f.read()
        magic, _, _, length, _ = struct.unpack_from("<4sIIII", data)
        if magic != b"glTF":
            raise ValueError("not a GLB file")
        doc = json.loads(data[20:20 + length])
        binary = data[28 + length:]
        accessors, views = doc["accessors"], doc["bufferViews"]

        def read(number, kind, width):
            item = accessors[number]
            view = views[item["bufferView"]]
            start = view.get("byteOffset", 0) + item.get("byteOffset", 0)
            values = array.array(kind)
            size = values.itemsize * width
            if view.get("byteStride", size) != size:
                raise ValueError("unsupported GLB layout")
            values.frombytes(binary[start:start + size * item["count"]])
            return values

        colours = []
        for material in doc.get("materials", []):
            rgba = material.get("pbrMetallicRoughness", {}).get("baseColorFactor", (1, 1, 1, 1))
            colours.append(tuple(rgba))

        self.positions, self.normals, self.parts = array.array("f"), array.array("f"), []
        meshes, largest = [], None
        for mesh in doc["meshes"]:
            groups, first = {}, len(self.positions)
            for item in mesh["primitives"]:
                if item.get("mode", 4) != 4 or "indices" not in item:
                    continue
                base = len(self.positions) // 3
                points = read(item["attributes"]["POSITION"], "f", 3)
                self.positions.extend(points)
                self.normals.extend(read(item["attributes"]["NORMAL"], "f", 3))
                kind = {5121: "B", 5123: "H", 5125: "I"}[accessors[item["indices"]]["componentType"]]
                colour = colours[item["material"]] if "material" in item else (0.8, 0.8, 0.8, 1)
                grey = colour[3] == 1 and 0.45 < min(colour[:3]) and max(colour[:3]) - min(colour[:3]) < 0.02
                key = colour, open_colour(points) if grey and points else None
                groups.setdefault(key, array.array("I")).extend(
                    [base + i for i in read(item["indices"], kind, 1)])
            meshes.append(groups)
            # The board covers more area than any other part. It is never moved or turned.
            points = self.positions[first:]
            if points:
                x, y, z = points[0::3], points[1::3], points[2::3]
                area = (max(x) - min(x)) * (max(z) - min(z))
                if largest is None or area > largest[0]:
                    largest = (area, min(x), max(x), max(y), min(z), max(z))
        if not largest or not largest[0]:
            raise ValueError("empty board")

        open_copper = []

        def walk(number, matrix):
            node = doc["nodes"][number]
            matrix = multiply(matrix, _node_matrix(node))
            if "mesh" in node:
                for (colour, opened), indices in meshes[node["mesh"]].items():
                    if matrix != IDENTITY:  # a component: its colours are stored as linear light
                        colour = tuple(c ** (1 / 2.2) for c in colour[:3]) + colour[3:]
                    elif opened:
                        # Drawn again after the mask, which then hides all but the open copper.
                        open_copper.append((matrix, opened, indices))
                        colour = COVERED
                    elif colour[3] == 1:  # gold has almost no blue
                        colour = GOLD if colour[2] < 0.1 else BODY
                    elif colour[3] < 0.88:
                        colour = colour[:3] + (MASK_ALPHA,)
                    else:  # printed text, which KiCad draws solid
                        colour = colour[:3] + (1,)
                    self.parts.append((matrix, colour, indices))
            for child in node.get("children", []):
                walk(child, matrix)

        for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
            walk(root, IDENTITY)
        self.parts.sort(key=lambda part: -part[1][3])  # see-through parts last
        text = [part for part in self.parts if part[0] == IDENTITY and min(part[1]) > 0.95]
        self.parts = [part for part in self.parts if part not in text] + text
        self.parts += open_copper

        _, x0, x1, top, z0, z1 = largest
        self.centre = (x0 + x1) / 2, top / 2, (z0 + z1) / 2
        self.scale = BOARD_UNITS / max(x1 - x0, z1 - z0)


def camera(s, centre, scale, aspect):
    """(projection, view) matrices that match kicad-cli for these settings."""
    distance = DISTANCE / max(MIN_ZOOM, float(s["zoom"]) / 100)
    near, far = max(0.1, distance - 12), distance + 12
    if s["perspective"]:
        projection = [1 / (HALF_VIEW * aspect), 0, 0, 0, 0, 1 / HALF_VIEW, 0, 0,
                      0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]
    else:
        half = distance * HALF_VIEW
        projection = [1 / (half * aspect), 0, 0, 0, 0, 1 / half, 0, 0,
                      0, 0, 2 / (near - far), 0, 0, 0, (far + near) / (near - far), 1]
    cx, sx = math.cos(math.radians(s["rotate_x"])), math.sin(math.radians(s["rotate_x"]))
    # KiCad turns the board before it flips it over, which reverses the turn seen from below.
    flip = -1 if s["side"] == "bottom" else 1
    cz, sz = math.cos(math.radians(s["rotate_z"])), flip * math.sin(math.radians(s["rotate_z"]))
    # GLB has y up and z towards the viewer; KiCad's camera has z up.
    model = [scale * flip, 0, 0, 0, 0, 0, scale * flip, 0, 0, -scale, 0, 0,
             -centre[0] * scale * flip, centre[2] * scale, -centre[1] * scale * flip, 1]
    view = multiply([cz, sz, 0, 0, -sz, cz, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1], model)
    view = multiply([1, 0, 0, 0, 0, cx, sx, 0, 0, -sx, cx, 0, 0, 0, 0, 1], view)
    view[12] += float(s["pan_x"]) * PAN_UNITS
    view[13] += float(s["pan_y"]) * PAN_UNITS
    view[14] -= distance
    return projection, view


def cinematic(s, part):
    """Settings at this part (0-1) of a cinematic turn: closer and lower half way, then back.

    Starts and ends at s without a jump in place or speed, so that the movie can loop.
    """
    near = (1 - math.cos(2 * math.pi * part)) / 2
    zoom, tilt = float(s["zoom"]), float(s["rotate_x"])
    closest = max(zoom, min(300, zoom * s["turn_zoom"] / 100))  # not into the components
    lower = min(12, max(0, 65 - abs(tilt)))  # stays above the horizon
    return dict(s, zoom=zoom * (closest / zoom) ** near,
                rotate_x=tilt + near * math.copysign(lower, tilt or -1))


def lights(s, from_below):
    """[(direction, (r, g, b))] for KiCad's lights, with directions in GLB space.

    The last one is the camera light, whose direction is in view space. The total is
    compressed, as in KiCad's raytraced pictures, so strong setups do not burn out.
    """
    def colour(name, share=1.0):
        level, value = s["lights"][name]
        return [int(value[i:i + 2], 16) / 255 * float(level) / 100 * share for i in (1, 3, 5)]

    up = math.sin(math.radians(float(s["lights"]["elevation"])))
    flat = math.cos(math.radians(float(s["lights"]["elevation"])))
    # KiCad mirrors the side lights below the board. OpenGL has too few lights for both sets.
    sign = -1 if from_below else 1
    result = [((0, 1, 0), colour("top")), ((0, -1, 0), colour("bottom"))]
    for turn in (45, 135, 225, 315):
        a = math.radians(turn)
        result.append(((flat * math.cos(a), sign * up, flat * math.sin(a)), colour("side")))
    result.append(((0, 0, 1), colour("camera")))
    facing = [sum(c) / 3 for _, c in result]
    total = facing[1 if from_below else 0] + up * sum(facing[2:6]) + facing[6]
    gain = 1.3 / (total + 0.35)
    return [(direction, [c * gain for c in rgb]) for direction, rgb in result]


def _library():
    if sys.platform == "darwin":
        gl = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
    elif os.name == "nt":
        gl = ctypes.WinDLL("opengl32")
    else:
        gl = ctypes.CDLL(ctypes.util.find_library("GL") or "libGL.so.1")
    f, i, p = ctypes.c_float, ctypes.c_int, ctypes.c_void_p
    for name, types in {
            "glClearColor": (f, f, f, f), "glColor4f": (f, f, f, f), "glLoadMatrixf": (p,),
            "glMultMatrixf": (p,), "glVertexPointer": (i, i, i, p), "glNormalPointer": (i, i, p),
            "glDrawElements": (i, i, i, p), "glLightfv": (i, i, p), "glLightModeli": (i, i),
            "glLightModelfv": (i, p), "glViewport": (i, i, i, i),
            "glRectf": (f, f, f, f), "glColor3f": (f, f, f), "glVertex2f": (f, f)}.items():
        getattr(gl, name).argtypes = types
    gl.glGenLists.restype = ctypes.c_uint
    return gl


class Scene:
    """Needs a current OpenGL context for every call."""

    def __init__(self, mesh):
        self.gl = gl = _library()
        self.centre, self.scale = mesh.centre, mesh.scale
        self.list = gl.glGenLists(1)
        if not self.list:
            raise RuntimeError("OpenGL is not available")
        gl.glEnableClientState(0x8074)  # GL_VERTEX_ARRAY
        gl.glEnableClientState(0x8075)  # GL_NORMAL_ARRAY
        gl.glVertexPointer(3, 0x1406, 0, mesh.positions.buffer_info()[0])
        gl.glNormalPointer(0x1406, 0, mesh.normals.buffer_info()[0])
        gl.glNewList(self.list, 0x1300)  # GL_COMPILE: copies the arrays to the GPU
        for matrix, colour, indices in mesh.parts:
            gl.glPushMatrix()
            gl.glMultMatrixf((ctypes.c_float * 16)(*matrix))
            gl.glColor4f(*colour)
            gl.glDrawElements(4, len(indices), 0x1405, indices.buffer_info()[0])
            gl.glPopMatrix()
        gl.glEndList()
        gl.glDisableClientState(0x8074)
        gl.glDisableClientState(0x8075)
        gl.glEnable(0x0B71)  # GL_DEPTH_TEST
        gl.glDepthFunc(0x0203)  # GL_LEQUAL
        gl.glEnable(0x0BE2)  # GL_BLEND
        gl.glBlendFunc(0x0302, 0x0303)
        gl.glEnable(0x0B50)  # GL_LIGHTING
        for number in range(7):
            gl.glEnable(0x4000 + number)  # GL_LIGHT0...
        gl.glEnable(0x0BA1)  # GL_NORMALIZE
        gl.glEnable(0x0B57)  # GL_COLOR_MATERIAL
        gl.glLightModeli(0x0B52, 1)  # GL_LIGHT_MODEL_TWO_SIDE
        gl.glLightModelfv(0x0B53, (ctypes.c_float * 4)(0.2, 0.2, 0.2, 1))

    def _backdrop(self, settings, width, height, cell):
        """The same checkerboard as the raytraced preview, the chosen colour, or KiCad's gradient."""
        gl = self.gl
        for mode in (0x1700, 0x1701):
            gl.glMatrixMode(mode)
            gl.glLoadMatrixf((ctypes.c_float * 16)(*IDENTITY))
        gl.glDisable(0x0B71)
        gl.glDisable(0x0B50)
        if settings["background"] == "transparent":
            gl.glColor3f(*[c / 255 for c in CHECKER[1]])
            w, h = 2 * cell / width, 2 * cell / height
            for row in range(math.ceil(height / cell)):
                for col in range(row % 2, math.ceil(width / cell), 2):
                    x, y = col * w - 1, 1 - row * h
                    gl.glRectf(x, y - h, x + w, y)
        elif settings["background"] == "colour":
            value = settings["background_colour"]
            gl.glColor3f(*[int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)])
            gl.glRectf(-1, -1, 1, 1)
        else:
            gl.glBegin(7)  # GL_QUADS
            for shade, y in (((0.8, 0.8, 0.9), 1), ((0.4, 0.4, 0.5), -1)):
                gl.glColor3f(*shade)
                gl.glVertex2f(-y, y)
                gl.glVertex2f(y, y)
            gl.glEnd()
        gl.glEnable(0x0B71)
        gl.glEnable(0x0B50)

    def draw(self, settings, width, height, cell):
        gl = self.gl
        projection, view = camera(settings, self.centre, self.scale, width / height)
        gl.glViewport(0, 0, width, height)
        gl.glClearColor(*[c / 255 for c in CHECKER[0]], 1)
        gl.glClear(0x4100)
        self._backdrop(settings, width, height, cell)
        gl.glMatrixMode(0x1701)
        gl.glLoadMatrixf((ctypes.c_float * 16)(*projection))
        gl.glMatrixMode(0x1700)
        # view[6] is how much the top of the board faces the camera.
        setup = lights(settings, view[6] < 0)
        for number, (direction, rgb) in enumerate(setup):
            on_board = number < len(setup) - 1
            gl.glLoadMatrixf((ctypes.c_float * 16)(*(view if on_board else IDENTITY)))
            gl.glLightfv(0x4000 + number, 0x1203, (ctypes.c_float * 4)(*direction, 0))
            gl.glLightfv(0x4000 + number, 0x1201, (ctypes.c_float * 4)(*rgb, 1))
        gl.glLoadMatrixf((ctypes.c_float * 16)(*view))
        gl.glCallList(self.list)
