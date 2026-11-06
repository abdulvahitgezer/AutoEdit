"""Caesar logosu: 8 bit pugio (Roma hançeri), sol üstten sağ alta.

Hançer önce kendi ekseninde (u: kabzadan uca uzunluk, v: enine) yarı genişlik profiliyle tanımlanır,
sonra 45° döndürülüp 32x32 piksel ızgaraya oturtulur. Bıçak pugio'ya özgü "bel verir": kökte geniş,
ortada daralır, yeniden genişler, sonra uzun bir uçla sivrilir. Ortada sırt çizgisi, kabzada ortası
şişkin tutamak, geniş balçak ve disk biçimli topuz vardır.

Çalıştırma:  python3 assets/make_logo.py   → assets/caesar_logo_{32,64,128,256}.png
Sadece stdlib.
"""
import os
import struct
import zlib

N = 32
PAL = {
    ".": None,
    "K": (24, 16, 20),      # dış çizgi
    "W": (246, 246, 236),   # çelik parıltı
    "L": (196, 204, 212),   # çelik açık
    "M": (132, 142, 156),   # çelik orta
    "D": (78, 84, 100),     # çelik koyu
    "G": (240, 196, 72),    # altın açık
    "O": (196, 132, 40),    # altın
    "B": (122, 70, 26),     # bronz koyu
    "R": (196, 30, 44),     # topuz taşı (kırmızı)
    "r": (120, 14, 28),
}

# Çapraz ızgara: s = x + y (kabzadan uca, her çapraz adım 2), d = x - y (enine; + sağ üst yan).
# Her s için |d| <= yarı genişlik olan pikseller boyanır; böylece kenarlar temiz 45° basamak olur.
PARTS = (
    # (s başlangıç, s bitiş dahil, parça, s'ye göre yarı genişlik listesi)
    (5, 12, "pommel", [2, 4, 5, 6, 6, 5, 4, 2]),
    (13, 22, "grip", [1, 2, 2, 3, 3, 2, 2, 1, 1, 1]),
    (23, 25, "guard", [7, 8, 7]),
    (26, 59, "blade", [5, 5, 5, 4, 4, 3, 3, 2, 2, 2, 3, 3, 4, 4, 4, 4, 4, 3, 3, 3, 3, 3, 2, 2, 2, 2, 2,
                       1, 1, 1, 1, 0, 0, 0]),
)


def part_at(s):
    for a, b, name, widths in PARTS:
        if a <= s <= b:
            return name, widths[s - a], s - a
    return None, -1, 0


def render():
    grid = [["."] * N for _ in range(N)]
    for y in range(N):
        for x in range(N):
            s, d = x + y, x - y
            part, hw, i = part_at(s)
            if part is None or abs(d) > hw:
                continue
            if part == "blade":
                if d in (0, 1) and s < 56:
                    c = "W"  # sırt çizgisi (oluk kenarı)
                elif d > 0:
                    c = "L" if d < hw else "M"
                else:
                    c = "M" if d > -hw else "D"
            elif part == "guard":
                c = "G" if d > 1 else ("O" if d > -3 else "B")
            elif part == "grip":
                if 3 <= i <= 8 and abs(d) <= 1:
                    c = "R" if d > 0 else "r"  # ortadaki şişkin düğüm: kırmızı sargı
                else:
                    c = "G" if d > 0 else ("O" if d > -2 else "B")
            else:  # disk topuz, ortasında taş
                if abs(d) <= 1 and 3 <= i <= 5:
                    c = "R" if d > 0 else "r"
                else:
                    c = "G" if d > 1 else ("O" if d > -3 else "B")
            grid[y][x] = c
    # dış çizgi: boş olup 4 komşusundan biri dolu olan pikseller
    out = [row[:] for row in grid]
    for y in range(N):
        for x in range(N):
            if grid[y][x] != ".":
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                xx, yy = x + dx, y + dy
                if 0 <= xx < N and 0 <= yy < N and grid[yy][xx] != ".":
                    out[y][x] = "K"
                    break
    return ["".join(r) for r in out]


def write_png(path, rows, scale):
    w, h = len(rows[0]) * scale, len(rows) * scale
    raw = bytearray()
    for r in rows:
        line = bytearray([0])
        for ch in r:
            c = PAL[ch]
            line += bytes((*c, 255) if c else (0, 0, 0, 0)) * scale
        raw += bytes(line) * scale
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


if __name__ == "__main__":
    rows = render()
    print("\n".join(rows))
    here = os.path.dirname(os.path.abspath(__file__))
    for s in (1, 2, 4, 8):
        write_png(os.path.join(here, f"caesar_logo_{N * s}.png"), rows, s)
