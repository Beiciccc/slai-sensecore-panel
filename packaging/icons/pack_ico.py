"""Pack PNG files into one .ico file (PNG-compressed entries, Windows Vista and later).

Usage: python3 pack_ico.py out.ico in16.png in32.png ...
"""

import struct
import sys


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("not a PNG file")
    return struct.unpack(">II", data[16:24])


def pack(out_path, png_paths):
    images = []
    for p in png_paths:
        with open(p, "rb") as f:
            data = f.read()
        w, h = png_size(data)
        if w != h or w > 256:
            raise ValueError("%s: icons must be square and at most 256 px" % p)
        images.append((w, data))
    images.sort(key=lambda item: item[0])
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = [], []
    for w, data in images:
        side = 0 if w == 256 else w  # 0 means 256 in the directory entry
        entries.append(struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    with open(out_path, "wb") as f:
        f.write(header + b"".join(entries) + b"".join(blobs))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.stderr.write(__doc__)
        sys.exit(2)
    pack(sys.argv[1], sys.argv[2:])
