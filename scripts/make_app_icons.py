"""Draw the home-screen icons (frontend/public/icons) with no image library: a white briefcase on blue.

Run:  python scripts/make_app_icons.py
"""

import struct
import zlib
from pathlib import Path

BLUE, WHITE = (36, 87, 197), (255, 255, 255)
OUT = Path(__file__).resolve().parent.parent / "frontend" / "public" / "icons"


def _inside_round(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _pixel(u, v):
    """u, v in 0..1 (centre of the pixel). The whole square is blue, so iOS/Android masks crop it cleanly."""
    body = _inside_round(u, v, 0.22, 0.36, 0.78, 0.76, 0.06)
    handle = _inside_round(u, v, 0.39, 0.25, 0.61, 0.40, 0.05) and not _inside_round(u, v, 0.44, 0.30, 0.56, 0.42, 0.02)
    clasp = 0.47 <= u <= 0.53 and 0.50 <= v <= 0.58
    seam = 0.53 <= v <= 0.555 and 0.22 <= u <= 0.78
    if clasp:
        return BLUE if not (0.485 <= u <= 0.515 and 0.52 <= v <= 0.56) else WHITE
    if seam and not clasp:
        return BLUE
    return WHITE if body or handle else BLUE


def png(size: int) -> bytes:
    ss = 3                                               # 3x3 samples per pixel: smooth edges
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            acc = [0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    c = _pixel((x + (sx + .5) / ss) / size, (y + (sy + .5) / ss) / size)
                    acc = [a + b for a, b in zip(acc, c)]
            rows += bytes(a // (ss * ss) for a in acc)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
        (OUT / name).write_bytes(png(size))
        print("wrote", OUT / name)
