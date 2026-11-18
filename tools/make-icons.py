"""
Build favicon.ico from favicon.svg and podlibre.icns from podlibre.svg.

Run this when the logo changes:

    QT_QPA_PLATFORM=offscreen env/bin/python tools/make-icons.py

Every size is rendered from the vector rather than resampled from one large
raster: a 16-pixel icon downscaled from 1024 is mud, and 16 pixels is the size
most people see most often.

Both outputs are containers written here rather than by a converter, for two
reasons found the hard way. ImageMagick writes a plain PNG when asked for
`.icns` -- the right pixels, the wrong file, which macOS refuses -- and it
writes the 256-pixel `.ico` entry as uncompressed BMP, which is a quarter of a
megabyte for one icon. The formats are simple enough to assemble exactly.
"""
from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SOURCE = os.path.join(ROOT, "podlibre.svg")

#: The same drawing with less in it, for the sizes where detail turns to
#: noise. The Windows icon is mostly seen at 16 to 48 pixels.
SMALL_SOURCE = os.path.join(ROOT, "favicon.svg")

#: Windows reads these out of the executable. BMP below 256 is what every
#: version has always understood; 256 is PNG, which is the convention and
#: saves 262 KB of uncompressed pixels.
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

#: The set `iconutil` produces from an .iconset, with Apple's own type codes.
#: The pairs are (type, pixel size); 10.7 and later read PNG in all of them.
ICNS_CHUNKS = (
    (b"icp4", 16),     # 16x16
    (b"icp5", 32),     # 32x32
    (b"ic11", 32),     # 16x16@2x
    (b"ic12", 64),     # 32x32@2x
    (b"ic07", 128),    # 128x128
    (b"ic13", 256),    # 128x128@2x
    (b"ic08", 256),    # 256x256
    (b"ic14", 512),    # 256x256@2x
    (b"ic09", 512),    # 512x512
    (b"ic10", 1024),   # 512x512@2x
)


def render(sizes, source: str = SOURCE) -> dict[int, bytes]:
    """Each size, rendered from the vector, as PNG bytes."""
    from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QApplication

    # Held in a name, both of them: Qt keeps C++ references to these while
    # Python does not, and a temporary one is collected underneath it.
    app = QApplication.instance() or QApplication([])      # noqa: F841
    renderer = QSvgRenderer(source)
    if not renderer.isValid():
        raise SystemExit(f"{source} is not an SVG Qt can read")

    out = {}
    for size in sorted(set(sizes)):
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()

        array = QByteArray()
        buffer = QBuffer(array)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        out[size] = bytes(array)
    return out


def bmp_payload(png: bytes, size: int) -> bytes:
    """One ICO entry in the old encoding: a headerless DIB, upside down.

    The height in the header is doubled because the format expects a 1-bit
    transparency mask after the pixels. The mask is written as zeroes: the
    pixels carry a real alpha channel, and every Windows since 2000 uses it.
    """
    from PySide6.QtGui import QImage

    image = QImage.fromData(png, "PNG").convertToFormat(
        QImage.Format.Format_ARGB32)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4, 0, 0, 0, 0)
    rows = []
    for y in range(size - 1, -1, -1):           # bottom-up
        row = bytearray()
        for x in range(size):
            colour = image.pixelColor(x, y)
            row += bytes((colour.blue(), colour.green(), colour.red(),
                          colour.alpha()))
        rows.append(bytes(row))
    mask = b"\x00" * (((size + 31) // 32) * 4 * size)
    return header + b"".join(rows) + mask


def write_ico(path: str, pngs: dict[int, bytes]) -> None:
    payloads = []
    for size in ICO_SIZES:
        if size >= 256:
            payloads.append((size, pngs[size]))
        else:
            payloads.append((size, bmp_payload(pngs[size], size)))

    directory = struct.pack("<HHH", 0, 1, len(payloads))
    offset = 6 + 16 * len(payloads)
    entries, blob = [], []
    for size, data in payloads:
        entries.append(struct.pack(
            "<BBBBHHII", size if size < 256 else 0, size if size < 256 else 0,
            0, 0, 1, 32, len(data), offset))
        blob.append(data)
        offset += len(data)

    with open(path, "wb") as handle:
        handle.write(directory + b"".join(entries) + b"".join(blob))


def write_icns(path: str, pngs: dict[int, bytes]) -> None:
    chunks = []
    for kind, size in ICNS_CHUNKS:
        data = pngs[size]
        chunks.append(kind + struct.pack(">I", len(data) + 8) + data)
    body = b"".join(chunks)
    with open(path, "wb") as handle:
        handle.write(b"icns" + struct.pack(">I", len(body) + 8) + body)


def main() -> int:
    ico = os.path.join(ROOT, "favicon.ico")
    icns = os.path.join(ROOT, "podlibre.icns")
    write_ico(ico, render(ICO_SIZES, SMALL_SOURCE))
    write_icns(icns, render(size for _kind, size in ICNS_CHUNKS))

    for path in (ico, icns):
        print(f"  {os.path.basename(path):<16} {os.path.getsize(path):>8} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
