"""Rebuild the original pixel artwork, including a Java Edition classic-arm skin. Pillow only."""

from itertools import pairwise
from pathlib import Path
from random import Random

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages/station"
ink, shade, green, light, mint = "#102c32", "#145454", "#178778", "#51d2a6", "#a8f8ce"
cream, gold, scarlet, brick, sun = "#fff2c8", "#ffcb64", "#fc7743", "#a84237", "#ffec93"


def sprite():
    im = Image.new("RGBA", (48, 48))
    d = ImageDraw.Draw(im)

    def box(x, y, w, h, color):
        d.rectangle((x, y, x + w - 1, y + h - 1), color)

    def panel(x, y, w, h, c, r=2):
        box(x + r, y, w - 2 * r, h, c)
        box(x, y + r, w, h - 2 * r, c)
        box(x + 1, y + 1, w - 2, h - 2, c)

    # Boots, backpack, arms and an asymmetric scarf.
    panel(15, 34, 11, 13, ink)
    panel(27, 34, 11, 13, ink)
    for x in [17, 29]:
        box(x, 37, 7, 8, shade)
        box(x, 42, 5, 2, green)
        box(x, 41, 3, 1, mint)
    panel(32, 22, 12, 16, ink)
    panel(34, 23, 8, 13, "#bb6541")
    box(35, 25, 7, 2, gold)
    panel(13, 24, 24, 16, ink)
    box(15, 28, 19, 10, green)
    box(28, 29, 6, 9, shade)
    box(17, 31, 2, 6, light)
    box(15, 36, 19, 2, "#824333")
    box(20, 35, 5, 4, ink)
    box(21, 36, 3, 2, gold)
    panel(7, 26, 10, 12, ink)
    box(9, 28, 6, 8, green)
    box(9, 33, 6, 3, cream)
    box(9, 28, 2, 4, light)
    panel(32, 26, 9, 14, ink)
    box(34, 28, 5, 9, green)
    box(34, 34, 5, 4, cream)
    box(34, 28, 2, 4, light)
    for x, y, w, h, c in [
        (32, 27, 12, 4, ink),
        (40, 28, 6, 5, ink),
        (33, 28, 9, 2, brick),
        (41, 29, 4, 3, scarlet),
        (12, 24, 25, 7, ink),
        (14, 25, 21, 5, brick),
        (14, 25, 17, 4, scarlet),
        (15, 26, 12, 2, gold),
        (24, 29, 7, 6, ink),
        (25, 29, 5, 5, scarlet),
        (25, 29, 2, 4, gold),
    ]:
        box(x, y, w, h, c)
    # The helmet is a portable observatory with two fins, a night visor and a headlamp.
    panel(6, 6, 34, 21, ink, 3)
    panel(8, 7, 30, 18, green, 3)
    panel(9, 8, 24, 12, light)
    box(11, 8, 16, 1, mint)
    box(33, 10, 5, 14, shade)
    for x in (7, 33):
        box(x, 3, 6, 7, ink)
        box(x + 1, 4, 4, 5, green)
        box(x + 1, 4, 3, 2, mint)
    panel(4, 14, 36, 9, ink)
    panel(6, 15, 32, 7, shade)
    panel(8, 12, 26, 14, ink)
    panel(9, 13, 24, 12, cream)
    panel(10, 14, 22, 10, ink)
    box(12, 15, 18, 1, "#275157")
    box(11, 16, 2, 2, "#275157")
    for x in (15, 25):
        box(x, 17, 3, 5, light)
        box(x, 17, 3, 3, mint)
        box(x, 17, 2, 1, "#ffffff")
    box(12, 21, 2, 1, scarlet)
    box(29, 21, 2, 1, scarlet)
    panel(35, 13, 6, 11, ink)
    box(36, 15, 4, 7, light)
    box(37, 17, 3, 4, green)
    panel(15, 4, 13, 10, ink)
    panel(17, 5, 9, 8, brick)
    box(18, 6, 7, 6, gold)
    box(19, 6, 5, 5, sun)
    box(19, 7, 3, 3, "#ffffff")
    # Hand lantern.
    panel(2, 30, 8, 9, ink)
    box(4, 31, 4, 7, gold)
    box(5, 31, 2, 5, cream)
    box(1, 29, 10, 2, ink)
    box(2, 38, 8, 2, ink)
    return im


def logo():
    s = sprite()
    s.resize((192, 192), Image.Resampling.NEAREST).save(PAGE / "scout.png")
    im = Image.new("RGBA", (64, 64))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, 63, 63), radius=14, fill="#0a393b")
    d.rounded_rectangle((1, 1, 62, 62), radius=13, fill="#1a635f")
    d.rounded_rectangle((2, 2, 61, 61), radius=12, fill="#114947")
    for x, y in [(9, 24), (48, 10), (56, 18), (13, 10), (5, 37), (56, 42)]:
        d.line((x - 1, y, x + 1, y), gold)
        d.line((x, y - 2, x, y + 2), sun)
    d.ellipse((8, 43, 55, 58), fill="#0d3337")
    im.alpha_composite(s.resize((56, 56), Image.Resampling.NEAREST), (3, 2))
    im.resize((512, 512), Image.Resampling.NEAREST).save(ROOT / "logo.png", optimize=True)
    im.resize((128, 128), Image.Resampling.NEAREST).save(PAGE / "icon.png", optimize=True)


def skin():
    im = Image.new("RGBA", (64, 64))
    d = ImageDraw.Draw(im)

    def r(x, y, w, h, c):
        d.rectangle((x, y, x + w - 1, y + h - 1), c)

    def cube(x, y, w, h, z, c):
        r(x + z, y, w * 2, z, c)
        r(x, y + z, (w + z) * 2, h, c)

    cube(0, 0, 8, 8, 8, green)
    r(8, 0, 8, 8, light)
    r(0, 8, 32, 1, light)
    r(0, 14, 32, 2, shade)
    r(8, 9, 8, 6, cream)
    r(8, 10, 8, 4, ink)
    r(9, 9, 6, 6, ink)
    for x in (10, 13):
        r(x, 11, 1, 2, mint)
    for x in (2, 18):
        r(x, 10, 4, 4, ink)
        r(x + 1, 11, 2, 2, light)
        r(32 + x, 10, 4, 4, shade)
        r(33 + x, 10, 2, 3, mint)
    r(42, 8, 4, 2, ink)
    r(43, 8, 2, 2, gold)
    r(43, 8, 1, 1, cream)
    r(24, 11, 8, 1, shade)
    r(25, 12, 6, 1, shade)
    cube(16, 16, 8, 12, 4, green)
    r(16, 20, 24, 2, brick)
    r(16, 20, 24, 1, scarlet)
    r(16, 30, 24, 2, ink)
    r(20, 22, 1, 8, light)
    r(26, 22, 2, 8, shade)
    r(23, 30, 2, 1, gold)
    r(22, 24, 2, 3, shade)
    r(16, 36, 24, 2, scarlet)
    r(20, 36, 6, 1, gold)
    r(25, 37, 2, 5, scarlet)
    r(25, 40, 2, 1, gold)
    r(32, 38, 8, 9, ink)
    r(33, 39, 6, 7, "#9e5033")
    r(33, 39, 6, 2, "#df8651")
    r(35, 41, 2, 2, gold)
    for x, y in [(40, 16), (32, 48)]:
        cube(x, y, 4, 12, 4, green)
        r(x, y + 5, 16, 1, light)
        r(x, y + 10, 16, 6, shade)
        r(x, y + 11, 16, 1, gold)
        r(x, y + 13, 16, 3, cream)
    for x, y in [(0, 16), (16, 48)]:
        cube(x, y, 4, 12, 4, shade)
        r(x, y + 4, 16, 1, ink)
        r(x, y + 11, 16, 5, ink)
        r(x, y + 12, 16, 1, green)
        r(x + 4, y + 14, 4, 1, light)
    im.save(ROOT / "assets" / "scout-classic.png")


def landscape():
    rng = Random(712)
    w, h = 460, 114
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)

    def rect(x, y, width, height, c):
        d.rectangle([x, y, x + width - 1, y + height - 1], c)

    def grad(a, b, f):
        return tuple(round(i + (j - i) * f) for i, j in zip(a, b, strict=True))

    for y in range(h):
        rect(0, y, w, 1, grad((18, 66, 78), (224, 191, 119), min(1, y / 100)))
    for _ in range(110):
        x, y = rng.randrange(w), rng.randrange(55)
        rect(x, y, 1, 1, rng.choice(["#65a4a5", "#9abcd0", "#ffe4ab"]))
    for x, y in [(302, 22), (427, 17), (246, 41), (225, 10)]:
        rect(x - 1, y, 3, 1, "#ffd576")
        rect(x, y - 1, 1, 4, "#ffeabe")
    for radius, color in [(18, "#9daa89"), (15, "#cebf86"), (12, "#ffd78a"), (10, "#fff3bf")]:
        d.ellipse([363 - radius, 38 - radius, 363 + radius, 38 + radius], fill=color)
    for x, y, c in [(335, 45, "#d6c18f"), (392, 29, "#77a7a3"), (277, 33, "#659c9c"), (221, 53, "#7fa89d")]:
        rect(x, y, 35, 2, c)
        rect(x + 5, y - 2, 20, 2, c)
        rect(x + 14, y - 4, 7, 2, c)

    def hills(nodes, c1, c2):
        for (x, y), (xx, yy) in pairwise(nodes):
            for n in range(x, xx, 3):
                m = int((y + (yy - y) * (n - x) / (xx - x)) // 3 * 3) + rng.choice([0, 0, 0, 3])
                rect(n, m, 3, h - m, c1 if yy < y else c2)

    hills(
        [(0, 57), (216, 77), (260, 39), (290, 67), (304, 51), (352, 74), (398, 39), (430, 56), (461, 35)],
        "#58918b",
        "#457d80",
    )
    hills([(0, 80), (260, 52), (275, 72), (305, 60), (371, 84), (429, 47), (461, 65)], "#397574", "#326467")
    rect(0, 82, w, 32, "#548c88")
    for _ in range(85):
        x, y = rng.randrange(230, 440), rng.randrange(82, 114)
        rect(
            x,
            y,
            rng.randint(3, 12),
            1,
            rng.choice(["#f7c777", "#d6ad70"]) if abs(x - 359) < 18 else "#7eb2a2",
        )

    def pine(x, y, scale, dark, lite):
        rect(x - scale, y - 12 * scale, 2 * scale, 12 * scale, dark)
        for j, n in [(13, 1), (11, 2), (9, 3), (7, 2), (6, 4), (4, 5)]:
            rect(x - n * scale, y - j * scale, 2 * n * scale, scale * 2, dark)
            rect(x - n * scale, y - j * scale, n * scale, scale, lite)

    for x in range(225, 328, 6):
        pine(x, rng.randrange(76, 89), 1, "#225955", "#2a6b60")
    for x in range(405, 467, 5):
        pine(x, rng.randrange(72, 87), 1, "#215052", "#2c6763")
    for x in range(0, 310, 5):
        rect(x, 83 + (x // 30) % 2 * 2, 5, 31, "#164648")
    for x in range(398, 461, 5):
        rect(x, 97 - (x - 395) // 10 * 2, 5, 30, "#133f40")
    for x, y in [(241, 91), (266, 86), (283, 92), (309, 90), (410, 97), (450, 90)]:
        pine(x, y, 2, "#164648", "#245b54")
    for x, y in [(252, 99), (279, 104), (439, 101), (463, 91)]:
        pine(x, y, 4, "#103638", "#18443e")
    for x in range(244, 407, 6):
        height = 92 + (x - 305) // 36 * 2 + rng.choice([0, 1])
        rect(x, height, 6, 28, ink)
        rect(x, height, 6, 3, "#35826b")
        rect(x, height, 6, 1, "#79bb78")
        if rng.randrange(2) == 0:
            rect(x + 1, height + 3, 2, 3, "#235a52")
        if rng.randrange(4) == 0:
            rect(x, height - 2, 1, 2, "#7cb975")
            rect(x + 2, height - 1, 1, 2, "#a5d78d")
    for x, y in [(273, 84), (306, 91), (363, 96), (381, 93)]:
        rect(x, y - 3, 1, 4, "#77be82")
        rect(x - 1, y - 4, 3, 1, gold)
        rect(x, y - 5, 1, 3, "#ffe898")
    for x in range(310):
        for y in range(h):
            im.putpixel(
                (x, y), grad((13, 50, 55), im.getpixel((x, y)), max(0, min(1, (x - 95) / 208)) ** 1.6)
            )
    im.paste(sprite(), (303, 47), sprite())
    im.save(PAGE / "valley.png", optimize=True)


if __name__ == "__main__":
    logo()
    skin()
    landscape()
