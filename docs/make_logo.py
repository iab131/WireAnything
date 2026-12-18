"""Writes docs/logo.svg: WIRE in big pixel letters, ANYTHING small, and routed wires underneath.

python3 docs/make_logo.py
"""
import os

GLYPHS = {  # 5 x 7 pixel letters
    "W": ["1...1", "1...1", "1...1", "1.1.1", "1.1.1", "11.11", "1...1"],
    "I": ["11111", "..1..", "..1..", "..1..", "..1..", "..1..", "11111"],
    "R": ["1111.", "1...1", "1...1", "1111.", "1.1..", "1..1.", "1...1"],
    "E": ["11111", "1....", "1....", "1111.", "1....", "1....", "11111"],
    "A": [".111.", "1...1", "1...1", "11111", "1...1", "1...1", "1...1"],
    "N": ["1...1", "11..1", "1.1.1", "1..11", "1...1", "1...1", "1...1"],
    "Y": ["1...1", "1...1", ".1.1.", "..1..", "..1..", "..1..", "..1.."],
    "T": ["11111", "..1..", "..1..", "..1..", "..1..", "..1..", "..1.."],
    "H": ["1...1", "1...1", "1...1", "11111", "1...1", "1...1", "1...1"],
    "G": [".111.", "1...1", "1....", "1.111", "1...1", "1...1", ".111."],
}
S = 320


def word(text, x, y, px, fill, shadow=None):
    """Rects for a word in pixel letters, its top-left at (x, y), each pixel px wide."""
    out = []
    for k, ch in enumerate(text):
        for r, row in enumerate(GLYPHS[ch]):
            for c, on in enumerate(row):
                if on == "1":
                    X, Y = x + (k * 6 + c) * px, y + r * px
                    if shadow:
                        out.append(f'<rect x="{X + px // 3}" y="{Y + px // 3}" width="{px}" height="{px}" fill="{shadow}"/>')
                    out.append(f'<rect x="{X}" y="{Y}" width="{px}" height="{px}" fill="{fill}"/>')
    return out


def width(text, px):
    return (len(text) * 6 - 1) * px


big, small = 12, 4
parts = [f'<rect width="{S}" height="{S}" fill="#eef1f5"/>']
parts += word("WIRE", (S - width("WIRE", big)) // 2, 62, big, "#1f8fff", "#0b1d3a")
parts += word("ANYTHING", (S - width("ANYTHING", small)) // 2, 166, small, "#0b1d3a")
wires = [("#e5352b", "40,232 112,232 136,256 280,256"), ("#f2b705", "40,248 104,248 128,272 280,272"),
         ("#21a35a", "40,264 96,264 120,288 280,288")]
parts += [f'<polyline points="{p}" fill="none" stroke="{c}" stroke-width="8" stroke-linejoin="miter"/>' for c, p in wires]
parts += [f'<rect x="{x}" y="{y}" width="12" height="12" fill="#0b1d3a"/>'
          for y in (226, 242, 258) for x in (28,)] + \
         [f'<rect x="{x}" y="{y}" width="12" height="12" fill="#0b1d3a"/>' for y in (250, 266, 282) for x in (280,)]
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{S}" height="{S}" viewBox="0 0 {S} {S}" '
       f'shape-rendering="crispEdges" role="img" aria-label="Wire Anything">\n' + "\n".join(parts) + "\n</svg>\n")
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.svg"), "w").write(svg)
assert width("WIRE", big) < S and width("ANYTHING", small) < S
print("wrote docs/logo.svg")
