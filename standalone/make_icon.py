"""Draws the PC Monitor icon (rounded tile, four bars, pulse line) and writes pc_monitor.ico.

Pure Python: signed-distance shapes with 1px anti-aliasing, PNG images packed into an ICO.
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def sd_round_rect(px, py, x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx, qy = abs(px - cx) - hx, abs(py - cy) - hy
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def sd_segment(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def render(size):
    s = size / 256
    bars = [(52, 120, "#3d7bf0"), (96, 70, "#5b95ff"), (140, 150, "#8fb6ff"), (184, 100, "#b78bff")]
    line = [(40, 118), (88, 118), (110, 72), (140, 160), (162, 108), (216, 108)]
    g0, g1 = hexrgb("#1d2b4a"), hexrgb("#0c1220")
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            px, py = (x + 0.5) / s, (y + 0.5) / s  # sample in 256-space
            aa = 0.5 / s  # half a target pixel, in 256-space
            d = sd_round_rect(px, py, 8, 8, 248, 248, 56)
            a = max(0.0, min(1.0, 0.5 - d / (2 * aa)))
            if a <= 0:
                rows += b"\0\0\0\0"
                continue
            t = (px + py) / 512
            col = [g0[i] + (g1[i] - g0[i]) * t for i in range(3)]
            for bx, bh, bc in bars:
                cov = max(0.0, min(1.0, 0.5 - sd_round_rect(px, py, bx, 200 - bh, bx + 26, 200, 7) / (2 * aa)))
                if cov:
                    c = hexrgb(bc)
                    col = [col[i] + (c[i] - col[i]) * cov for i in range(3)]
            dl = min(sd_segment(px, py, *line[i], *line[i + 1]) for i in range(len(line) - 1)) - 4.5
            cov = max(0.0, min(1.0, 0.5 - dl / (2 * aa)))
            if cov:
                col = [col[i] + (255 - col[i]) * cov for i in range(3)]
            rows += bytes((round(col[0]), round(col[1]), round(col[2]), round(a * 255)))
    return rows


def png(size, raw):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def main():
    sizes = [256, 64, 48, 32, 24, 16]
    images = [png(sz, render(sz)) for sz in sizes]
    with open(os.path.join(HERE, "pc_monitor.png"), "wb") as f:
        f.write(images[0])
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for sz, img in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", sz % 256, sz % 256, 0, 0, 1, 32, len(img), offset + len(data))
        data += img
    with open(os.path.join(HERE, "pc_monitor.ico"), "wb") as f:
        f.write(header + entries + data)
    print("wrote pc_monitor.ico", sizes)


if __name__ == "__main__":
    main()
