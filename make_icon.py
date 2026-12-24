#!/usr/bin/env python3
"""make_icon.py OUT.png --- draws the app icon (a rounded square with an open book) with the standard library only."""
import struct
import sys
import zlib

N = 1024
TEAL, PAPER, INK = (31, 92, 115), (252, 251, 248), (23, 74, 94)


def inside_round(x, y, r=200, m=60):
    x0, y0, x1, y1 = m, m, N - m, N - m
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return x0 <= x <= x1 and y0 <= y <= y1 and (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def pixel(x, y):
    if not inside_round(x, y):
        return (0, 0, 0, 0)
    # two open pages (parallelograms) meeting at a spine, with text lines
    for sign in (-1, 1):
        px = (x - N / 2) * sign
        if 30 <= px <= 360 and 300 + (px - 30) * -0.06 <= y <= 740 + (px - 30) * -0.06:
            line = (y - 340) % 80
            if px > 90 and 340 < y < 700 and 10 < line < 24 and px < 320:
                return (*INK, 255)
            return (*PAPER, 255)
    if abs(x - N / 2) < 14 and 300 <= y <= 740:
        return (*INK, 255)
    return (*TEAL, 255)


def png(path):
    raw = bytearray()
    for y in range(N):
        raw.append(0)
        for x in range(N):
            raw.extend(pixel(x, y))
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    open(path, "wb").write(data)


if __name__ == "__main__":
    png(sys.argv[1] if len(sys.argv) > 1 else "icon.png")
