"""Ikon momen Nexus Cut (kill, assist, objektif, dll).

Semua ikon digambar sendiri pakai Pillow saat app jalan, jadi tidak butuh file
gambar tambahan dan tidak memakai aset milik game.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw

S = 128  # digambar besar lalu diperkecil supaya halus


def _rgba(hex_color: str, a: int = 255):
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def _light(col, k=0.5):
    r, g, b, a = col
    return (int(r + (255 - r) * k), int(g + (255 - g) * k), int(b + (255 - b) * k), a)


def _rot(points, deg, cx=S / 2, cy=S / 2):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [(cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c) for x, y in points]


def _sword_pts():
    # pedang tegak: bilah, pelindung, gagang, pommel (dalam koordinat 128)
    blade = [(64, 8), (74, 24), (72, 82), (56, 82), (54, 24)]
    guard = [(38, 82), (90, 82), (90, 92), (38, 92)]
    grip = [(59, 92), (69, 92), (69, 112), (59, 112)]
    pommel = (64, 116, 8)
    return blade, guard, grip, pommel


def _draw_sword(d, col, deg):
    blade, guard, grip, (px, py, pr) = _sword_pts()
    for poly in (blade, guard, grip):
        d.polygon(_rot(poly, deg), fill=col)
    (cx, cy), = _rot([(px, py)], deg)
    d.ellipse((cx - pr, cy - pr, cx + pr, cy + pr), fill=col)


def _kill(d, col):
    _draw_sword(d, col, 45)


def _multi(d, col):
    _draw_sword(d, col, 40)
    _draw_sword(d, col, -40)


def _assist(d, col):
    # perisai dengan tanda plus (membantu tim)
    shield = [(64, 8), (112, 24), (108, 70), (64, 120), (20, 70), (16, 24)]
    d.polygon(shield, fill=col)
    hole = (0, 0, 0, 0)
    d.rectangle((58, 36, 70, 92), fill=hole)
    d.rectangle((36, 58, 92, 70), fill=hole)


def _death(d, col):
    # tengkorak
    d.ellipse((18, 10, 110, 96), fill=col)
    d.rounded_rectangle((38, 78, 90, 118), radius=10, fill=col)
    hole = (0, 0, 0, 0)
    d.ellipse((34, 44, 58, 70), fill=hole)
    d.ellipse((70, 44, 94, 70), fill=hole)
    d.polygon([(64, 72), (56, 88), (72, 88)], fill=hole)
    for x in (50, 64, 78):
        d.rectangle((x - 3, 102, x + 3, 118), fill=hole)


def _blood(d, col):
    # tetesan darah
    d.polygon([(64, 6), (100, 66), (28, 66)], fill=col)
    d.ellipse((26, 44, 102, 120), fill=col)
    d.ellipse((44, 70, 60, 92), fill=_light(col))


def _crown(d, col):
    d.polygon([(12, 40), (40, 66), (64, 22), (88, 66), (116, 40), (104, 100), (24, 100)], fill=col)
    d.rectangle((24, 106, 104, 118), fill=col)
    for x, y in ((12, 40), (64, 22), (116, 40)):
        d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=col)


def _flame(d, col):
    # api (naga)
    d.polygon([(64, 4), (98, 52), (104, 86), (64, 124), (24, 86), (30, 52), (46, 70)], fill=col)
    d.ellipse((24, 56, 104, 124), fill=col)
    d.polygon([(64, 56), (82, 90), (64, 112), (46, 90)], fill=_light(col))


def _horns(d, col):
    # kepala monster bertanduk (baron / objektif besar)
    d.polygon([(16, 8), (46, 44), (30, 56)], fill=col)
    d.polygon([(112, 8), (82, 44), (98, 56)], fill=col)
    d.ellipse((22, 34, 106, 118), fill=col)
    hole = (0, 0, 0, 0)
    d.polygon([(40, 66), (58, 74), (42, 84)], fill=hole)
    d.polygon([(88, 66), (70, 74), (86, 84)], fill=hole)
    d.rectangle((50, 96, 78, 102), fill=hole)


def _bolt(d, col):
    # petir (steal)
    d.polygon([(74, 4), (26, 72), (58, 72), (46, 124), (102, 50), (68, 50), (84, 4)], fill=col)


def _trophy(d, col):
    # piala (ace)
    d.polygon([(30, 10), (98, 10), (92, 54), (64, 76), (36, 54)], fill=col)
    d.ellipse((30, 22, 98, 78), fill=col)
    d.arc((6, 16, 44, 60), 90, 270, fill=col, width=9)
    d.arc((84, 16, 122, 60), 270, 90, fill=col, width=9)
    d.rectangle((56, 74, 72, 98), fill=col)
    d.rounded_rectangle((34, 98, 94, 118), radius=6, fill=col)


def _star(d, col):
    pts = []
    for i in range(10):
        r = 58 if i % 2 == 0 else 24
        a = math.radians(-90 + i * 36)
        pts.append((64 + r * math.cos(a), 68 + r * math.sin(a)))
    d.polygon(pts, fill=col)


DRAW = {
    "KILL": _kill, "ASSIST": _assist, "DEATH": _death, "FIRSTBLOOD": _blood,
    "DOUBLEKILL": _multi, "TRIPLEKILL": _multi, "QUADRAKILL": _multi, "PENTAKILL": _crown,
    "DRAGON": _flame, "BARON": _horns, "STEAL": _bolt, "ACE": _trophy, "MANUAL": _star,
}
# angka kecil di ikon multikill
BADGE = {"DOUBLEKILL": "2", "TRIPLEKILL": "3", "QUADRAKILL": "4"}


@lru_cache(maxsize=None)
def icon(kind: str, color: str, px: int = 64) -> Image.Image:
    """Ikon persegi RGBA untuk satu jenis momen."""
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    DRAW.get(kind, _star)(d, _rgba(color))
    badge = BADGE.get(kind)
    if badge:
        d.ellipse((76, 76, 126, 126), fill=(11, 15, 23, 255))
        d.ellipse((80, 80, 122, 122), fill=_rgba(color))
        _digit(d, badge, (101, 101), 26, (11, 15, 23, 255))
    return img.resize((px, px), Image.LANCZOS)


# angka digambar dengan garis supaya tidak bergantung pada font yang terpasang
_SEG = {  # 7 segmen: a b c d e f g
    "2": "abged", "3": "abgcd", "4": "fgbc",
}


def _digit(d, ch, center, h, col):
    cx, cy = center
    w, t = h * 0.6, max(3, int(h * 0.18))
    x0, x1 = cx - w / 2, cx + w / 2
    y0, ym, y1 = cy - h / 2, cy, cy + h / 2
    seg = {
        "a": (x0, y0, x1, y0), "g": (x0, ym, x1, ym), "d": (x0, y1, x1, y1),
        "f": (x0, y0, x0, ym), "b": (x1, y0, x1, ym), "e": (x0, ym, x0, y1), "c": (x1, ym, x1, y1),
    }
    for s in _SEG.get(ch, ""):
        d.line(seg[s], fill=col, width=t)
