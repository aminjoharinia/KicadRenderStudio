"""Puts rendered PNG frames together as an animated GIF or PNG (APNG).

wxPython's GIF writer only takes pictures that already have at most 256 colours, and has
nothing to reduce them, so both formats are written here. Needs no wx.
"""
import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
# 4 x 4 ordered dither. Its pattern stays still between frames, so it does not flicker.
BAYER = (0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5)
CLEAR = 255  # palette number of the see-through colour


def _chunks(data):
    if data[:8] != SIGNATURE:
        raise ValueError("not a PNG file")
    at = 8
    while at < len(data):
        length, = struct.unpack_from(">I", data, at)
        yield data[at + 4:at + 8], data[at + 8:at + 8 + length]
        at += length + 12


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def write_apng(paths, output, delay):
    """Join PNG files, unchanged, as an endless animation. delay is in milliseconds."""
    header, number = None, 0
    with open(output, "wb") as f:
        for path in paths:
            with open(path, "rb") as source:
                chunks = list(_chunks(source.read()))
            size = chunks[0][1]
            if header is None:
                header = size
                f.write(SIGNATURE + _chunk(b"IHDR", header))
                f.write(_chunk(b"acTL", struct.pack(">II", len(paths), 0)))
            elif size != header:
                raise ValueError("the frames have different formats")
            f.write(_chunk(b"fcTL", struct.pack(">I", number) + header[:8] +
                           struct.pack(">IIHHBB", 0, 0, delay, 1000, 0, 0)))
            number += 1
            data = b"".join(body for kind, body in chunks if kind == b"IDAT")
            if path == paths[0]:
                f.write(_chunk(b"IDAT", data))
            else:
                f.write(_chunk(b"fdAT", struct.pack(">I", number) + data))
                number += 1
        f.write(_chunk(b"IEND", b""))


def read_png(path):
    """(width, height, channels, pixels) of an 8-bit RGB or RGBA PNG file."""
    with open(path, "rb") as f:
        chunks = list(_chunks(f.read()))
    width, height, depth, kind, _, _, interlaced = struct.unpack(">IIBBBBB", chunks[0][1])
    if depth != 8 or kind not in (2, 6) or interlaced:
        raise ValueError("unsupported PNG format")
    step = 3 if kind == 2 else 4
    raw = zlib.decompress(b"".join(body for name, body in chunks if name == b"IDAT"))
    stride = width * step
    pixels, above = bytearray(), bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        method, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if method == 1:
            for i in range(step, stride):
                line[i] = (line[i] + line[i - step]) & 255
        elif method == 2:
            line = bytearray([(a + b) & 255 for a, b in zip(line, above)])
        elif method == 3:
            for i in range(stride):
                left = line[i - step] if i >= step else 0
                line[i] = (line[i] + (left + above[i]) // 2) & 255
        elif method == 4:
            for i in range(stride):
                a, c = (line[i - step], above[i - step]) if i >= step else (0, 0)
                b = above[i]
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        pixels += line
        above = line
    return width, height, step, bytes(pixels)


def make_palette(counts, size):
    """At most size colours for {(r, g, b): count}, by splitting the widest group at its middle."""
    def box(items):
        ranges = [max(c[i] for c, _ in items) - min(c[i] for c, _ in items) for i in range(3)]
        wide = max(ranges)
        # The root keeps a large plain background from taking most of the colours.
        return wide * sum(n for _, n in items) ** 0.5, ranges.index(wide), items

    boxes = [box(list(counts.items()))]
    while len(boxes) < size:
        best = max(range(len(boxes)), key=lambda i: boxes[i][0])
        score, axis, items = boxes[best]
        if not score:
            break
        items.sort(key=lambda item: item[0][axis])
        half, total, cut = sum(n for _, n in items) / 2, 0, 1
        for cut, (_, n) in enumerate(items[:-1], 1):
            total += n
            if total >= half:
                break
        boxes[best] = box(items[:cut])
        boxes.append(box(items[cut:]))
    result = []
    for _, _, items in boxes:
        total = sum(n for _, n in items)
        result.append(tuple(round(sum(c[i] * n for c, n in items) / total) for i in range(3)))
    return result


def lzw(indices):
    """The pixels as GIF image data, with 8 bits per pixel."""
    out, bits, held = bytearray(), 0, 0
    start = {bytes((i,)): i for i in range(256)}
    table, size, free = dict(start), 9, 258
    bits, held = 256, 9  # the clear code comes first
    word = b""
    for i in range(len(indices)):
        longer = word + indices[i:i + 1]
        if longer in table:
            word = longer
            continue
        bits |= table[word] << held
        held += size
        while held >= 8:
            out.append(bits & 255)
            bits >>= 8
            held -= 8
        if free < 4096:
            table[longer] = free
            if free == 1 << size:
                size += 1
            free += 1
        else:
            bits |= 256 << held
            held += size
            table, size, free = dict(start), 9, 258
        word = longer[-1:]
    bits |= table[word] << held
    held += size
    # The reader adds one more entry here, which may make its codes longer.
    if free == 1 << size and size < 12:
        size += 1
    bits |= 257 << held
    held += size
    out += bits.to_bytes((held + 7) // 8, "little")
    parts = [bytes((len(out[i:i + 255]),)) + out[i:i + 255] for i in range(0, len(out), 255)]
    return b"\x08" + b"".join(parts) + b"\0"


def write_gif(paths, output, delay, progress=None):
    """An endless GIF with one palette for all frames. delay is in milliseconds.

    progress(done) is called after each frame, and may raise to stop.
    """
    # Sample all frames, so that a colour seen from one side only is not missed.
    counts = {}
    for path in paths[::max(1, len(paths) // 9)]:
        _, _, step, pixels = read_png(path)
        for i in range(0, len(pixels), step * 7):
            if step == 3 or pixels[i + 3] >= 128:
                key = pixels[i] & 252, pixels[i + 1] & 252, pixels[i + 2] & 252
                counts[key] = counts.get(key, 0) + 1
    palette = make_palette(counts or {(0, 0, 0): 1}, CLEAR)
    nearest = {}

    def find(r, g, b):
        return min(range(len(palette)), key=lambda n: (
            2 * (palette[n][0] - r) ** 2 + 4 * (palette[n][1] - g) ** 2 + 3 * (palette[n][2] - b) ** 2))

    table = b"".join(bytes(c) for c in palette).ljust(768, b"\0")
    offsets = [round((v + 0.5) / 16 * 12 - 6) for v in BAYER]
    with open(output, "wb") as f:
        for done, path in enumerate(paths, 1):
            width, height, step, pixels = read_png(path)
            if done == 1:
                f.write(b"GIF89a" + struct.pack("<HHBBB", width, height, 0xF7, 0, 0) + table)
                f.write(b"\x21\xff\x0bNETSCAPE2.0\x03\x01\0\0\0")
            indices, i = bytearray(), 0
            for y in range(height):
                row = offsets[y % 4 * 4:y % 4 * 4 + 4]
                for x in range(width):
                    if step == 4 and pixels[i + 3] < 128:
                        indices.append(CLEAR)
                    else:
                        d = row[x & 3]
                        key = (pixels[i] + d) >> 2, (pixels[i + 1] + d) >> 2, (pixels[i + 2] + d) >> 2
                        number = nearest.get(key)
                        if number is None:
                            number = nearest[key] = find(*[v * 4 + 2 for v in key])
                        indices.append(number)
                    i += step
            # Restore to background after each frame, or see-through pixels show the last one.
            flags = 0x09 if step == 4 else 0x04
            f.write(b"\x21\xf9\x04" + struct.pack("<BHB", flags, max(2, round(delay / 10)), CLEAR) + b"\0")
            f.write(b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0) + lzw(bytes(indices)))
            if progress:
                progress(done)
        f.write(b"\x3b")
